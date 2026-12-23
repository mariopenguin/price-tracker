from typing import Optional

from app.scrapers import extract
from app.scrapers.base import ScrapeResult, scrape_with_fallback


def parse(soup, url: str) -> Optional[ScrapeResult]:
    return extract.from_jsonld(soup, url) or extract.from_selectors(
        soup, url,
        price=".price-sale, .sale-price, [itemprop='price']",
        name="h1, [itemprop='name']",
        image="[itemprop='image'], .product-image img",
    )


def scrape(url: str) -> ScrapeResult:
    return scrape_with_fallback(url, parse)
