from app.scrapers import extract
from app.scrapers.base import ScrapeResult, scrape_with_fallback


def scrape(url: str) -> ScrapeResult:
    """Tiendas sin lector propio: datos estructurados y, en el navegador, también selectores habituales."""
    return scrape_with_fallback(url, extract.generic, loose=True)
