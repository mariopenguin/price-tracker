import asyncio
import logging
import threading
from datetime import datetime, timedelta, timezone
from apscheduler.schedulers.background import BackgroundScheduler
from app.backup import daily_backup
from app.config import settings

logger = logging.getLogger(__name__)

FAILURE_ALERT_THRESHOLD = 3  # fallos consecutivos antes de avisar
HISTORY_KEEPALIVE = timedelta(days=7)  # fila de histórico aunque el precio no cambie
MIN_POINTS_FOR_LOW = 3  # con menos puntos "mínimo histórico" no significa nada

KNOWN_DOMAINS = {
    "amazon.es", "amazon.com", "mediamarkt.es",
    "pccomponentes.com", "elcorteingles.es", "ebay.es", "ebay.com",
}


# Productos que se están comprobando ahora mismo, venga la orden del planificador, la web o el bot
_checking: set[int] = set()
_checking_lock = threading.Lock()


def _claim(product_id: int) -> bool:
    with _checking_lock:
        if product_id in _checking:
            return False
        _checking.add(product_id)
        return True


def _release(product_id: int) -> None:
    with _checking_lock:
        _checking.discard(product_id)


def is_checking(product_id: int) -> bool:
    return product_id in _checking


def check_all_products() -> None:
    """Synchronous job entry point — runs async logic in a new event loop."""
    asyncio.run(_check_all_products_async())


async def _check_all_products_async() -> None:
    from app.database import SessionLocal
    from app.models import Product
    from sqlalchemy import select
    from urllib.parse import urlparse

    async with SessionLocal() as db:
        result = await db.execute(select(Product).where(Product.is_active == True))
        products = result.scalars().all()

    # Process known-domain products first, then generic/browser-based ones
    standard = [p for p in products if any(d in urlparse(p.url).netloc for d in KNOWN_DOMAINS)]
    generic = [p for p in products if p not in standard]

    for product in standard + generic:
        try:
            await check_product(product.id, product.url)
        except Exception as e:
            logger.error(f"Unexpected error processing product {product.id}: {e}")


async def check_product(product_id: int, url: str) -> bool:
    """Comprueba un producto. False si ya había otra comprobación suya en marcha."""
    if not _claim(product_id):
        return False
    try:
        await _scrape_product(product_id, url)
    finally:
        _release(product_id)
    return True


_background: set[asyncio.Task] = set()  # asyncio no guarda referencia a las tareas sueltas


def start_check(product_id: int, url: str) -> None:
    """Lanza la comprobación sin esperar a que termine (con el navegador puede pasar del minuto)."""
    if not _claim(product_id):
        return

    async def run():
        try:
            await _scrape_product(product_id, url)
        except Exception as e:
            logger.error(f"Unexpected error processing product {product_id}: {e}")
        finally:
            _release(product_id)

    task = asyncio.get_running_loop().create_task(run())
    _background.add(task)
    task.add_done_callback(_background.discard)


async def _scrape_product(product_id: int, url: str) -> None:
    from app.database import SessionLocal
    from app.models import Product, PriceHistory, PriceCheckFailure
    from app.scrapers import scraper_for
    from app.scrapers.base import ScrapeError
    from app.notifier import should_notify, format_notification, send_telegram_message
    from app.models import User
    from sqlalchemy import select

    scrape_fn = scraper_for(url)
    scrape_result = None
    last_error = None
    loop = asyncio.get_event_loop()
    for attempt in range(2):
        try:
            scrape_result = await loop.run_in_executor(None, scrape_fn, url)
            if scrape_result:
                break
        except ScrapeError as e:  # ya incluye el segundo intento con el navegador
            last_error = str(e)
            break
        except Exception as e:
            last_error = str(e)
            logger.warning(f"Attempt {attempt + 1} failed for {url}: {e}")

    if not scrape_result:
        logger.error(f"Could not get price for {url}: {last_error}")
        async with SessionLocal() as db:
            product = await db.get(Product, product_id)  # puede haberse borrado mientras tanto
            if product:
                reason = last_error or "No se pudo extraer el precio de la página"
                db.add(PriceCheckFailure(product_id=product_id, reason=reason[:300]))
                await db.commit()
                streak = await _failure_streak(db, product_id)
                if streak == FAILURE_ALERT_THRESHOLD:  # == para avisar una sola vez por racha
                    user = await db.get(User, product.user_id)
                    if user and user.telegram_chat_id:
                        send_telegram_message(
                            user.telegram_chat_id,
                            f"⚠️ No consigo leer el precio de «{product.name}» "
                            f"({streak} intentos seguidos fallidos).\nMotivo: {reason}\n🔗 {product.url}",
                        )
        return

    async with SessionLocal() as db:
        product = await db.get(Product, product_id)
        if not product:
            return

        old_price = float(product.current_price) if product.current_price else None
        new_price = scrape_result.price
        # Importes en monedas distintas no se pueden comparar: esa vez no se avisa de bajada
        currency_changed = old_price is not None and product.currency != scrape_result.currency

        prior = (await db.execute(
            select(PriceHistory.price, PriceHistory.recorded_at)
            .where(PriceHistory.product_id == product.id)
            .order_by(PriceHistory.recorded_at.desc())
        )).all()
        historic_low = (
            old_price is not None
            and len(prior) >= MIN_POINTS_FOR_LOW
            and new_price < min(float(p) for p, _ in prior)
        )
        if not _is_redundant(prior, new_price):
            db.add(PriceHistory(product_id=product.id, price=new_price))

        product.current_price = new_price
        product.currency = scrape_result.currency
        product.last_checked_at = datetime.now(timezone.utc)
        if scrape_result.name and product.name in ("Producto", "Producto Amazon"):
            product.name = scrape_result.name
        if scrape_result.image_url and not product.image_url:
            product.image_url = scrape_result.image_url

        await db.commit()

        # Send notification if applicable
        if not currency_changed and should_notify(
            old=old_price,
            new=new_price,
            notify_on_drop=product.notify_on_drop,
            target_price=float(product.target_price) if product.target_price else None,
            target_pct=float(product.target_percentage) if product.target_percentage else None,
            historic_low=historic_low,
        ):
            user = await db.get(User, product.user_id)
            if user and user.telegram_chat_id:
                msg = format_notification(
                    product.name, old_price, new_price, product.url,
                    currency=product.currency, historic_low=historic_low,
                )
                send_telegram_message(user.telegram_chat_id, msg)


def _is_redundant(prior: list, new_price: float) -> bool:
    """Mismo precio que la última fila y reciente: no hace falta otra fila (prior: más nueva primero)."""
    if not prior:
        return False
    last_price, last_at = prior[0]
    if last_at.tzinfo is None:
        last_at = last_at.replace(tzinfo=timezone.utc)
    return float(last_price) == new_price and datetime.now(timezone.utc) - last_at < HISTORY_KEEPALIVE


async def _failure_streak(db, product_id: int) -> int:
    """Fallos registrados desde el último chequeo con éxito (last_checked_at)."""
    from sqlalchemy import select, func
    from app.models import Product, PriceCheckFailure

    product = await db.get(Product, product_id)
    q = select(func.count()).select_from(PriceCheckFailure).where(PriceCheckFailure.product_id == product_id)
    if product.last_checked_at:
        q = q.where(PriceCheckFailure.recorded_at > product.last_checked_at)
    return (await db.execute(q)).scalar_one()


def create_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler()
    scheduler.add_job(
        check_all_products,
        "interval",
        hours=settings.check_interval_hours,
        id="check_prices",
        replace_existing=True,
        # Sin esto el primer chequeo tarda un intervalo entero en llegar tras cada arranque
        # (la Pi se apaga a menudo y los precios quedaban días sin refrescar).
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=60),
    )
    # Cada 6 h y no a una hora fija porque la Pi se apaga a menudo; solo se crea una copia al día
    scheduler.add_job(
        daily_backup,
        "interval",
        hours=6,
        id="backup",
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=30),
    )
    return scheduler
