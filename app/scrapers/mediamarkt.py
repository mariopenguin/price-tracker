from typing import Optional

from app.scrapers import extract
from app.scrapers.base import ScrapeResult, scrape_with_fallback


def parse(soup, url: str) -> Optional[ScrapeResult]:
    return extract.from_jsonld(soup, url) or extract.from_selectors(
        soup, url,
        price="[data-test='product-price'], .price",
        name="h1",
        image="img.product-image, img[data-test='product-image']",
    )


def scrape(url: str) -> ScrapeResult:
    return scrape_with_fallback(url, parse)
