import logging
from typing import Optional
import requests as req
from app.config import settings

logger = logging.getLogger(__name__)


_SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£"}


def should_notify(
    old: Optional[float],
    new: float,
    notify_on_drop: bool,
    target_price: Optional[float],
    target_pct: Optional[float],
    historic_low: bool = False,
) -> bool:
    """Returns True if a notification should be sent based on price change and user settings."""
    if old is None:  # primer chequeo: solo tiene sentido el precio objetivo
        return target_price is not None and new <= target_price
    if new >= old:
        return False
    if notify_on_drop or historic_low:
        return True
    if target_price is not None and new <= target_price:
        return True
    if target_pct is not None:
        drop_pct = ((old - new) / old) * 100
        if drop_pct >= target_pct:
            return True
    return False


def _fmt(price: float, currency: str) -> str:
    num = f"{price:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{num} {_SYMBOLS.get(currency, currency)}"


def format_notification(
    name: str,
    old_price: Optional[float],
    new_price: float,
    url: str,
    currency: str = "EUR",
    historic_low: bool = False,
) -> str:
    lines = [f"📉 {name}"]
    if historic_low:
        lines.append("🏆 Mínimo histórico")
    if old_price is None:
        lines.append(f"Precio actual:   {_fmt(new_price, currency)}")
    else:
        drop_pct = ((old_price - new_price) / old_price) * 100
        lines.append(f"Precio anterior: {_fmt(old_price, currency)}")
        lines.append(f"Precio actual:   {_fmt(new_price, currency)} (-{drop_pct:.1f}%)")
    lines.append(f"🔗 {url}")
    return "\n".join(lines)


def send_telegram_message(chat_id: str, text: str) -> bool:
    if not settings.telegram_bot_token:
        return False
    for attempt in range(2):
        try:
            resp = req.post(
                f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
                json={"chat_id": chat_id, "text": text},
                timeout=10,
            )
            if resp.ok:
                return True
            logger.warning("Telegram devolvió %s (intento %d)", resp.status_code, attempt + 1)
        except Exception as e:
            logger.warning("Telegram falló (intento %d): %s", attempt + 1, type(e).__name__)
    return False
