from typing import Optional

from app.scrapers.base import (
    ProductUnavailable, ScrapeResult, default_currency, detect_currency,
    parse_price, scrape_with_fallback,
)

# Zonas con el precio del producto, de más a menos fiable. Nunca se busca en toda la página:
# los carruseles de recomendados y patrocinados llevan precios de otros productos.
PRICE_AREAS = [
    "#corePriceDisplay_desktop_feature_div .priceToPay",
    "#corePrice_feature_div",
    "#corePriceDisplay_desktop_feature_div",
    "#corePriceDisplay_mobile_feature_div",
    "#apex_desktop",
    "#price_inside_buybox",
    "#priceblock_dealprice",
    "#priceblock_ourprice",
    "#desktop_buybox",
    "#buybox",
    "#centerCol",
]


def _is_other_price(el) -> bool:
    """Precio tachado, precio por unidad (€/kg) o de un carrusel."""
    return bool(el.find_parent(class_=["a-text-price", "a-carousel", "pricePerUnit"]))


def _price_text(area) -> Optional[str]:
    if area.get("id", "").startswith("price"):  # diseños antiguos: el precio es el propio elemento
        return area.get_text(strip=True)
    for el in area.select(".a-offscreen"):
        text = el.get_text(strip=True)
        if text and not _is_other_price(el):
            return text
    for whole in area.select(".a-price-whole"):
        if _is_other_price(whole):
            continue
        parent = whole.parent
        frac = parent.select_one(".a-price-fraction")
        symbol = parent.select_one(".a-price-symbol")
        digits = "".join(c for c in whole.get_text() if c.isdigit())
        if digits:
            return f"{digits},{frac.get_text(strip=True) if frac else '00'} {symbol.get_text(strip=True) if symbol else ''}"
    return None


def parse(soup, url: str) -> Optional[ScrapeResult]:
    availability = soup.find(id="availability")
    status = availability.get_text(" ", strip=True).lower() if availability else ""
    if soup.select_one("#outOfStock") or status.startswith(("no disponible", "currently unavailable")):
        raise ProductUnavailable("El producto no está disponible en Amazon ahora mismo")

    for selector in PRICE_AREAS:
        area = soup.select_one(selector)
        text = _price_text(area) if area else None
        if not text:
            continue
        try:
            price = parse_price(text)
        except ValueError:
            continue
        title = soup.find(id="productTitle")
        img = soup.find(id="landingImage")
        return ScrapeResult(
            price=price,
            currency=detect_currency(text, default_currency(url)),
            name=title.get_text(strip=True) if title else "Producto Amazon",
            image_url=img.get("src") if img else None,
        )
    return None


def scrape(url: str) -> ScrapeResult:
    return scrape_with_fallback(url, parse)
