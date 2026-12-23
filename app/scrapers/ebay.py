from typing import Optional

from app.scrapers import extract
from app.scrapers.base import ScrapeResult, scrape_with_fallback


def parse(soup, url: str) -> Optional[ScrapeResult]:
    result = extract.from_jsonld(soup, url) or extract.from_selectors(
        soup, url,
        price="#prcIsum, .x-price-primary [itemprop='price'], .x-price-primary",
        name="#itemTitle, h1.x-item-title__mainTitle",
        image="#icImg, .ux-image-carousel-item img",
    )
    if result:
        result.name = result.name.removeprefix("Detalles sobre").strip()
    return result


def scrape(url: str) -> ScrapeResult:
    return scrape_with_fallback(url, parse)
