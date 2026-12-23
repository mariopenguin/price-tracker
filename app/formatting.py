from datetime import datetime, timezone
from typing import Optional

_SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£"}


def currency_symbol(currency: Optional[str]) -> str:
    return _SYMBOLS.get(currency or "EUR", currency or "€")


def fmt_price(price, currency: Optional[str] = "EUR") -> str:
    """Precio al estilo español: 1.234,56 €"""
    num = f"{float(price):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{num} {currency_symbol(currency)}"


def as_utc(dt: datetime) -> datetime:
    """SQLite devuelve las fechas sin zona horaria, pero siempre se guardan en UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def time_ago(dt: Optional[datetime]) -> str:
    if dt is None:
        return "nunca"
    minutes = int((datetime.now(timezone.utc) - as_utc(dt)).total_seconds() // 60)
    if minutes < 1:
        return "ahora mismo"
    if minutes < 60:
        return f"hace {minutes} min"
    if minutes < 48 * 60:
        return f"hace {minutes // 60} h"
    return f"hace {minutes // (24 * 60)} días"
