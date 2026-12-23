"""Extracción común a todas las tiendas: datos estructurados de la página."""
import json
from typing import Iterator, Optional

from app.scrapers.base import (
    ScrapeResult, clean_currency, default_currency, detect_currency,
    parse_machine_price, parse_price,
)


def image_url(image) -> Optional[str]:
    """Normaliza el campo 'image' del JSON-LD, que puede ser string, dict o lista."""
    if isinstance(image, str):
        return image or None
    if isinstance(image, dict):
        return image_url(image.get("contentUrl") or image.get("url"))
    if isinstance(image, list) and image:
        return image_url(image[0])
    return None


def element_price(el) -> float:
    """Precio de un elemento: el atributo content o data-price si lo tiene, o su texto."""
    content = el.get("content") or el.get("data-price")
    return parse_machine_price(content) if content else parse_price(el.get_text())


def _products(data) -> Iterator[dict]:
    if isinstance(data, list):
        for item in data:
            yield from _products(item)
    elif isinstance(data, dict):
        kind = data.get("@type")
        if kind == "Product" or (isinstance(kind, list) and "Product" in kind):
            yield data
        yield from _products(data.get("@graph"))


def _offer_price(offers) -> tuple:
    """(precio, moneda) de la primera oferta con precio."""
    for offer in offers if isinstance(offers, list) else [offers]:
        if not isinstance(offer, dict):
            continue
        raw = offer.get("price") or offer.get("lowPrice")
        if raw:
            return parse_machine_price(raw), offer.get("priceCurrency")
        spec = offer.get("priceSpecification")
        if spec:
            price, currency = _offer_price(spec)
            if price:
                return price, currency or offer.get("priceCurrency")
    return None, None


def from_jsonld(soup, url: str) -> Optional[ScrapeResult]:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            for data in _products(json.loads(script.string or "", strict=False)):
                price, currency = _offer_price(data.get("offers"))
                if price:
                    return ScrapeResult(
                        price=price,
                        currency=clean_currency(currency, default_currency(url)),
                        name=str(data.get("name") or "Producto"),
                        image_url=image_url(data.get("image")),
                    )
        except ValueError:
            continue
    return None


def from_selectors(soup, url: str, price: str, name: str, image: str) -> Optional[ScrapeResult]:
    """Lee la ficha con los selectores CSS propios de una tienda."""
    price_el, name_el = soup.select_one(price), soup.select_one(name)
    if not price_el or not name_el:
        return None
    try:
        value = element_price(price_el)
    except ValueError:
        return None
    img = soup.select_one(image)
    return ScrapeResult(
        price=value,
        currency=detect_currency(price_el.get_text(), default_currency(url)),
        name=name_el.get_text(strip=True) or "Producto",
        image_url=(img.get("src") or img.get("content")) if img else None,
    )


def from_microdata(soup, url: str) -> Optional[ScrapeResult]:
    result = from_selectors(
        soup, url,
        price="[itemprop='price']",
        name="[itemprop='name'], h1",
        image="[itemprop='image']",
    )
    currency_el = soup.select_one("[itemprop='priceCurrency']")
    if result and currency_el:
        result.currency = clean_currency(currency_el.get("content") or currency_el.get_text(), result.currency)
    return result


def from_open_graph(soup, url: str) -> Optional[ScrapeResult]:
    def meta(*names):
        for name in names:
            el = soup.find("meta", property=name)
            if el and el.get("content"):
                return el["content"]
        return None

    price, title = meta("product:price:amount", "og:price:amount"), meta("og:title")
    if not price or not title:
        return None
    try:
        value = parse_machine_price(price)
    except ValueError:
        return None
    return ScrapeResult(
        price=value,
        currency=clean_currency(meta("product:price:currency", "og:price:currency"), default_currency(url)),
        name=title,
        image_url=meta("og:image"),
    )


def generic(soup, url: str) -> Optional[ScrapeResult]:
    return from_jsonld(soup, url) or from_microdata(soup, url) or from_open_graph(soup, url)
