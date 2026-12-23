"""Alta y estado de los productos, común a la web y al bot."""
import asyncio
from urllib.parse import urlparse

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PriceCheckFailure, PriceHistory, Product, utcnow
from app.scrapers import normalize_url, scraper_for
from app.scrapers.base import ScrapeError

MAX_PRODUCTS = 100


class LimitReached(Exception):
    """El usuario ya tiene MAX_PRODUCTS productos."""


class InvalidUrl(Exception):
    """El texto no es un enlace web."""


async def add_product(db: AsyncSession, user_id: int, url: str) -> Product:
    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise InvalidUrl

    count = await db.scalar(
        select(func.count()).select_from(Product)
        .where(Product.user_id == user_id, Product.is_active == True)  # noqa: E712
    )
    if (count or 0) >= MAX_PRODUCTS:
        raise LimitReached

    url = normalize_url(url)
    result, reason = None, "No se pudo obtener el precio al añadir el producto"
    try:
        result = await asyncio.get_running_loop().run_in_executor(None, scraper_for(url), url)
    except ScrapeError as e:
        reason = str(e)

    if result:
        product = Product(
            user_id=user_id, url=url, name=result.name[:500], current_price=result.price,
            currency=result.currency, last_checked_at=utcnow(), image_url=result.image_url,
            price_history=[PriceHistory(price=result.price)],
        )
    else:
        product = Product(
            user_id=user_id, url=url, name="Producto",
            check_failures=[PriceCheckFailure(reason=reason[:300])],
        )
    db.add(product)
    await db.commit()
    return product


async def failing_products(db: AsyncSession, user_id: int) -> dict[int, dict]:
    """Productos cuyo último chequeo falló: {id: {"count": fallos seguidos, "reason": último motivo}}."""
    rows = await db.execute(
        select(PriceCheckFailure.product_id, PriceCheckFailure.reason)
        .join(Product, Product.id == PriceCheckFailure.product_id)
        .where(
            Product.user_id == user_id,
            or_(Product.last_checked_at.is_(None), PriceCheckFailure.recorded_at > Product.last_checked_at),
        )
        .order_by(PriceCheckFailure.recorded_at)
    )
    failing: dict[int, dict] = {}
    for product_id, reason in rows:
        entry = failing.setdefault(product_id, {"count": 0, "reason": ""})
        entry["count"] += 1
        entry["reason"] = reason
    return failing
