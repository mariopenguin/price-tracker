"""«Comprobar ahora», mínimo histórico, productos que fallan y descarga de la copia."""
import asyncio
import threading
from datetime import datetime, timedelta, timezone

import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import scheduler
from app.models import PriceCheckFailure, PriceHistory, Product
from app.scrapers.base import ScrapeError, ScrapeResult
from tests.test_routes import _create_user, _login, chdir_to_app, client, db_session, test_engine  # noqa: F401


@pytest_asyncio.fixture
async def user(client, db_session):  # noqa: F811
    user = await _create_user(db_session)
    client.cookies.set("access_token", (await _login(client)).cookies["access_token"])
    return user


async def _product(db, user, prices=(), **kw):
    now = datetime.now(timezone.utc)
    product = Product(
        user_id=user.id, url="https://t.example/p", name="Cafetera",
        current_price=prices[-1] if prices else None,
        price_history=[
            PriceHistory(price=p, recorded_at=now - timedelta(days=len(prices) - i)) for i, p in enumerate(prices)
        ], **kw,
    )
    db.add(product)
    await db.commit()
    return product


async def test_check_now_updates_price_in_background(client, db_session, user, test_engine, monkeypatch):  # noqa: F811
    product = await _product(db_session, user, [100])
    monkeypatch.setattr("app.database.SessionLocal",
                        async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False))
    shop_answers = threading.Event()

    def slow_shop(url):
        shop_answers.wait(5)
        return ScrapeResult(80.0, "EUR", "P", None)

    monkeypatch.setattr("app.scrapers.scraper_for", lambda url: slow_shop)

    r = await client.post(f"/product/{product.id}/check")
    assert r.headers["location"] == f"/product/{product.id}"
    assert (await client.get("/checking")).json() == {"ids": [product.id]}
    assert "Comprobando" in (await client.get(f"/product/{product.id}")).text

    shop_answers.set()
    await asyncio.gather(*scheduler._background)
    assert (await client.get("/checking")).json() == {"ids": []}
    assert "80,00 €" in (await client.get("/")).text


async def test_check_now_only_for_own_products(client, db_session, user):  # noqa: F811
    other = await _create_user(db_session, email="o@x.com", username="o")
    product = await _product(db_session, other)
    assert (await client.post(f"/product/{product.id}/check")).status_code == 404
    assert not scheduler.is_checking(product.id)


async def test_dashboard_shows_historic_low(client, db_session, user):  # noqa: F811
    await _product(db_session, user, [100, 80, 90])
    text = (await client.get("/")).text
    assert "Mínimo: 80,00 €" in text and "En su mínimo" not in text


async def test_dashboard_highlights_product_at_its_low(client, db_session, user):  # noqa: F811
    await _product(db_session, user, [100, 80])
    assert "En su mínimo histórico" in (await client.get("/")).text


async def test_price_that_never_changed_is_not_highlighted(client, db_session, user):  # noqa: F811
    await _product(db_session, user, [100, 100])
    assert "En su mínimo" not in (await client.get("/")).text


async def test_failing_product_is_visible_until_it_recovers(client, db_session, user):  # noqa: F811
    now = datetime.now(timezone.utc)
    product = await _product(db_session, user, [100], last_checked_at=now - timedelta(hours=3))
    for hours, reason in ((5, "viejo"), (2, "error 500"), (1, "error 403")):
        db_session.add(PriceCheckFailure(product_id=product.id, reason=reason, recorded_at=now - timedelta(hours=hours)))
    await db_session.commit()
    for path in ("/", f"/product/{product.id}"):
        assert "error 403" in (await client.get(path)).text
    assert "2 fallos seguidos" in (await client.get("/")).text

    product.last_checked_at = now
    await db_session.commit()
    text = (await client.get("/")).text
    assert "no se está actualizando" not in text and "fallos" not in text


async def test_prices_use_the_product_currency(client, db_session, user):  # noqa: F811
    product = await _product(db_session, user, [1299.5], currency="USD")
    for path in ("/", f"/product/{product.id}"):
        text = (await client.get(path)).text
        assert "1.299,50 $" in text and "€" not in text


async def test_add_product_saves_the_failure_reason(client, db_session, user, monkeypatch):  # noqa: F811
    def blocked(url):
        raise ScrapeError("error 403")
    monkeypatch.setattr("app.tracking.scraper_for", lambda url: blocked)
    r = await client.post("/product/add", data={"url": "https://t.example/p"})
    assert r.status_code == 302
    assert (await db_session.scalars(select(PriceCheckFailure.reason))).all() == ["error 403"]


async def test_add_product_rejects_non_web_links(client, db_session, user):  # noqa: F811
    r = await client.post("/product/add", data={"url": "file:///etc/passwd"})
    assert "no parece un enlace" in r.text
    assert (await db_session.scalars(select(Product))).all() == []


async def test_backup_download_is_admin_only(client, db_session, user, tmp_path, monkeypatch):  # noqa: F811
    import sqlite3
    from app import backup
    path = tmp_path / "db.sqlite3"
    with sqlite3.connect(path) as con:
        con.execute("CREATE TABLE t (x)")
    monkeypatch.setattr(backup.settings, "database_url", f"sqlite+aiosqlite:///{path}")

    assert (await client.get("/admin/backup")).status_code == 403
    user.is_admin = True
    await db_session.commit()
    r = await client.get("/admin/backup")
    assert r.status_code == 200 and r.content.startswith(b"SQLite format 3")
