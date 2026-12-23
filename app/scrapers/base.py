import logging
import re
from dataclasses import dataclass
from typing import Callable, Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
    "Accept-Language": "es-ES,es;q=0.9",
}

NO_PRICE = "No se encontró el precio en la página"
BLOCKED = "La tienda ha bloqueado la lectura automática (captcha)"

# Textos propios de páginas de bloqueo, no de fichas de producto
_BLOCK_TITLES = ("just a moment", "access denied", "attention required", "robot check", "un momento")
_BLOCK_MARKERS = "form[action*='validateCaptcha'], #challenge-form, #cf-challenge-running"


@dataclass
class ScrapeResult:
    price: float
    currency: str
    name: str
    image_url: Optional[str]


class ScrapeError(Exception):
    """No se pudo leer el precio. El mensaje es el motivo que verá el usuario."""


class ProductUnavailable(ScrapeError):
    """La página se leyó bien, pero el producto no está a la venta: no sirve reintentar."""


Parser = Callable[[BeautifulSoup, str], Optional[ScrapeResult]]


# ── Precios y monedas ─────────────────────────────────────────────────────────

def parse_price(text: str) -> float:
    """Lee el primer precio de un texto: «1.299,99 €», «$1,299.99», «1.299 €»..."""
    m = re.search(r"\d{1,3}(?:[\s\u00a0\u202f]\d{3})+(?!\d)(?:[.,]\d+)?|\d[\d.,]*", text or "")
    if not m:
        raise ValueError(f"Sin precio en {text!r}")
    num = re.sub(r"\s", "", m.group()).rstrip(".,")
    last = max(num.rfind(","), num.rfind("."))
    if last != -1:
        sep = num[last]
        both = "," in num and "." in num
        # «1.299» o «1.299.000»: separador de miles, no decimales
        if not both and (num.count(sep) > 1 or (len(num) - last - 1 == 3 and num[:last] != "0")):
            num = num.replace(sep, "")
        else:
            num = re.sub(r"[.,]", "", num[:last]) + "." + num[last + 1:]
    price = float(num)
    if price <= 0:
        raise ValueError(f"Precio no válido en {text!r}")
    return price


def parse_machine_price(raw) -> float:
    """Precio de datos estructurados (JSON-LD, content="..."): el punto siempre es decimal."""
    try:
        price = float(str(raw).strip())
    except ValueError:
        return parse_price(str(raw))
    if not 0 < price < float("inf"):
        raise ValueError(f"Precio no válido: {raw!r}")
    return price


def default_currency(url: str) -> str:
    domain = (urlparse(url).hostname or "").lower()
    return "USD" if domain.endswith(("amazon.com", "ebay.com")) else "EUR"


def detect_currency(text: str, default: str) -> str:
    text = (text or "").upper()
    for symbol, code in (("€", "EUR"), ("EUR", "EUR"), ("£", "GBP"), ("GBP", "GBP"), ("$", "USD"), ("USD", "USD")):
        if symbol in text:
            return code
    return default


def clean_currency(raw, default: str) -> str:
    code = str(raw or "").strip().upper()
    return code if re.fullmatch(r"[A-Z]{3}", code) else default


# ── Descarga ──────────────────────────────────────────────────────────────────

def check_not_blocked(soup: BeautifulSoup) -> None:
    title = soup.title.get_text(strip=True).lower() if soup.title else ""
    if title.startswith(_BLOCK_TITLES) or soup.select_one(_BLOCK_MARKERS):
        raise ScrapeError(BLOCKED)


def fetch(url: str) -> BeautifulSoup:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
    except requests.Timeout:
        raise ScrapeError("La tienda tardó demasiado en responder")
    except requests.RequestException as e:
        raise ScrapeError(f"No se pudo conectar con la tienda ({type(e).__name__})")
    if resp.status_code in (404, 410):
        raise ProductUnavailable(f"La página del producto ya no existe (error {resp.status_code})")
    if resp.status_code != 200:
        raise ScrapeError(f"La tienda rechazó la petición (error {resp.status_code})")
    soup = BeautifulSoup(resp.text, "html.parser")
    check_not_blocked(soup)
    return soup


def scrape_with_fallback(url: str, parse: Parser, loose: bool = False) -> ScrapeResult:
    """Petición simple primero; si no da un precio, segundo intento con el navegador.

    loose: en el navegador, aceptar también cualquier elemento que parezca un precio.
    Solo para tiendas desconocidas; en las demás podría leer el precio de otro producto.
    """
    try:
        result = parse(fetch(url), url)
        if result:
            return result
        reason = NO_PRICE
    except ProductUnavailable:
        raise
    except ScrapeError as e:
        reason = str(e)
    except Exception:  # página con un formato inesperado: el navegador aún puede leerla
        logger.exception(f"Error al leer {url}")
        reason = NO_PRICE

    from app.scrapers import js_scraper
    try:
        return js_scraper.scrape(url, parse, loose)
    except ProductUnavailable:
        raise
    except ScrapeError as e:
        raise ScrapeError(reason if str(e) == reason else f"{reason}. Con el navegador: {e}")
