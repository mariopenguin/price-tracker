import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import scheduler
from app.models import User, Product, PriceHistory, PriceCheckFailure


@pytest.mark.asyncio
async def test_failed_check_is_recorded_in_history(db_session, monkeypatch):
    user = User(email="f@b.com", username="fail", password_hash="h")
    db_session.add(user)
    await db_session.flush()
    product = Product(user_id=user.id, url="https://example.com/p", name="P")
    db_session.add(product)
    await db_session.commit()

    monkeypatch.setattr(
        "app.database.SessionLocal",
        async_sessionmaker(db_session.bind, class_=AsyncSession, expire_on_commit=False),
    )

    def boom(url):
        raise RuntimeError("chromium crashed")

    monkeypatch.setattr("app.scrapers.scraper_for", lambda url: boom)

    await scheduler._scrape_product(product.id, product.url)

    failures = (await db_session.execute(select(PriceCheckFailure))).scalars().all()
    assert [f.reason for f in failures] == ["chromium crashed"]
    assert (await db_session.execute(select(PriceHistory))).scalars().all() == []



from datetime import datetime, timedelta, timezone
from app.scrapers.base import ScrapeResult


async def _setup(db_session, monkeypatch, scraper, chat_id="42", **product_kw):
    user = User(email="s@b.com", username="s", password_hash="h", telegram_chat_id=chat_id)
    db_session.add(user)
    await db_session.flush()
    product = Product(user_id=user.id, url="https://example.com/p", name="P", **product_kw)
    db_session.add(product)
    await db_session.commit()
    monkeypatch.setattr(
        "app.database.SessionLocal",
        async_sessionmaker(db_session.bind, class_=AsyncSession, expire_on_commit=False),
    )
    monkeypatch.setattr("app.scrapers.scraper_for", lambda url: scraper)
    sent = []
    monkeypatch.setattr("app.notifier.send_telegram_message", lambda chat, text: sent.append(text))
    return product, sent


def _boom(url):
    raise RuntimeError("blocked")


@pytest.mark.asyncio
async def test_alert_sent_once_after_three_consecutive_failures(db_session, monkeypatch):
    product, sent = await _setup(db_session, monkeypatch, _boom)
    for _ in range(5):
        await scheduler._scrape_product(product.id, product.url)
    assert len(sent) == 1 and "No consigo leer" in sent[0]


@pytest.mark.asyncio
async def test_success_resets_failure_streak(db_session, monkeypatch):
    product, sent = await _setup(db_session, monkeypatch, _boom)
    for _ in range(2):
        await scheduler._scrape_product(product.id, product.url)
    monkeypatch.setattr("app.scrapers.scraper_for", lambda url: lambda u: ScrapeResult(10.0, "EUR", "P", None))
    await scheduler._scrape_product(product.id, product.url)
    monkeypatch.setattr("app.scrapers.scraper_for", lambda url: _boom)
    for _ in range(2):
        await scheduler._scrape_product(product.id, product.url)
    assert sent == []


@pytest.mark.asyncio
async def test_unchanged_price_not_duplicated_in_history(db_session, monkeypatch):
    ok = lambda u: ScrapeResult(10.0, "EUR", "P", None)
    product, _ = await _setup(db_session, monkeypatch, ok)
    for _ in range(3):
        await scheduler._scrape_product(product.id, product.url)
    assert len((await db_session.execute(select(PriceHistory))).scalars().all()) == 1


@pytest.mark.asyncio
async def test_unchanged_price_recorded_again_after_keepalive(db_session, monkeypatch):
    ok = lambda u: ScrapeResult(10.0, "EUR", "P", None)
    product, _ = await _setup(db_session, monkeypatch, ok)
    db_session.add(PriceHistory(
        product_id=product.id, price=10,
        recorded_at=datetime.now(timezone.utc) - timedelta(days=8),
    ))
    await db_session.commit()
    await scheduler._scrape_product(product.id, product.url)
    assert len((await db_session.execute(select(PriceHistory))).scalars().all()) == 2


@pytest.mark.asyncio
async def test_historic_low_triggers_notification(db_session, monkeypatch):
    prices = iter([100.0, 110.0, 105.0, 95.0])
    product, sent = await _setup(
        db_session, monkeypatch, lambda u: ScrapeResult(next(prices), "EUR", "P", None)
    )
    for _ in range(4):
        await scheduler._scrape_product(product.id, product.url)
    # 110→105 es bajada pero con solo 2 puntos previos no cuenta; 105→95 supera el mínimo (100)
    assert len(sent) == 1 and "Mínimo histórico" in sent[0]


@pytest.mark.asyncio
async def test_scrape_error_is_not_retried_and_reason_reaches_the_alert(db_session, monkeypatch):
    from app.scrapers.base import ScrapeError
    calls = []

    def blocked(url):
        calls.append(url)
        raise ScrapeError("La tienda rechazó la petición (error 403)")

    product, sent = await _setup(db_session, monkeypatch, blocked)
    for _ in range(3):
        await scheduler._scrape_product(product.id, product.url)
    assert len(calls) == 3  # el segundo intento ya lo hace el propio lector, con el navegador
    assert "error 403" in sent[0]


@pytest.mark.asyncio
async def test_currency_is_saved_and_a_change_is_not_a_drop(db_session, monkeypatch):
    ok = lambda u: ScrapeResult(90.0, "USD", "P", None)
    product, sent = await _setup(db_session, monkeypatch, ok, current_price=100, currency="EUR", notify_on_drop=True)
    await scheduler._scrape_product(product.id, product.url)
    await db_session.refresh(product)
    assert (product.currency, float(product.current_price), sent) == ("USD", 90.0, [])


@pytest.mark.asyncio
async def test_same_product_is_not_checked_twice_at_once(db_session, monkeypatch):
    product, _ = await _setup(db_session, monkeypatch, _boom)
    assert scheduler._claim(product.id)
    try:
        assert await scheduler.check_product(product.id, product.url) is False
    finally:
        scheduler._release(product.id)
    assert await scheduler.check_product(product.id, product.url) is True
    assert not scheduler.is_checking(product.id)
