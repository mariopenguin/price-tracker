import os
import signal
import logging
import threading
from typing import Optional

from bs4 import BeautifulSoup

from app.scrapers import extract
from app.scrapers.base import (
    NO_PRICE, Parser, ScrapeError, ScrapeResult, check_not_blocked,
    default_currency, detect_currency, parse_machine_price, parse_price,
)

_browser_lock = threading.Lock()
logger = logging.getLogger(__name__)

# Reap zombie child processes automatically (chromium subprocesos muertos)
# Solo funciona en el hilo principal; ignorar si se importa desde un worker thread
try:
    signal.signal(signal.SIGCHLD, signal.SIG_IGN)
except ValueError:
    pass

# Chromedriver paths — ordered by platform
CHROMEDRIVER_PATHS = [
    "/usr/bin/chromedriver",                     # Debian Docker (chromium-driver)
    "/usr/lib/chromium-browser/chromedriver",    # Raspberry Pi OS (chromium-chromedriver)
    "/usr/lib/chromium/chromedriver",            # Debian native
]

# Chromium/Chrome binary paths
CHROMIUM_PATHS = [
    "/usr/bin/chromium-browser",                                      # Raspberry Pi OS
    "/usr/bin/chromium",                                              # Debian / Ubuntu
    "/usr/bin/google-chrome",                                         # Linux Chrome
    "/Applications/Chromium.app/Contents/MacOS/Chromium",            # macOS Chromium
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",  # macOS Chrome
]

BROWSER_ARGS = [
    "--headless",
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--disable-extensions",
    "--mute-audio",
    "--window-size=1920,1080",
]

PRICE_SELECTORS = [
    "[itemprop='price']",
    "[data-testid='price']",
    "[data-pl='product-price']",
    ".product-price-value",
    ".price-current",
    ".uniform-banner-box-price",
    "[class*='price']",
]

NAME_SELECTORS = [
    "[itemprop='name']",
    "[data-pl='product-title']",
    ".product-title",
    "h1",
]

# Detectar selenium una sola vez al importar
try:
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.chrome.service import Service
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.common.by import By
    _SELENIUM_AVAILABLE = True
except ImportError:
    _SELENIUM_AVAILABLE = False
    logger.warning(
        "Selenium no está instalado — el scraping JS está desactivado. "
        "Instálalo con: pip install selenium"
    )


def _find(paths: list) -> Optional[str]:
    for p in paths:
        if os.path.exists(p):
            return p
    return None


def scrape(url: str, parse: Parser = extract.generic, loose: bool = True) -> ScrapeResult:
    """Abre la página en Chromium y la lee con `parse`; con `loose`, también con PRICE_SELECTORS."""
    if not _SELENIUM_AVAILABLE:
        raise ScrapeError("el navegador no está instalado")

    options = Options()
    for arg in BROWSER_ARGS:
        options.add_argument(arg)
    options.add_argument(
        "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)

    chromium_path = _find(CHROMIUM_PATHS)
    if chromium_path:
        options.binary_location = chromium_path

    chromedriver_path = _find(CHROMEDRIVER_PATHS)
    service = Service(executable_path=chromedriver_path) if chromedriver_path else Service()

    with _browser_lock:
        driver = None
        try:
            driver = webdriver.Chrome(service=service, options=options)
            driver.set_page_load_timeout(60)

            # Ocultar automatización antes de cargar la página
            try:
                driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
                    "source": """
                        Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                        Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3] });
                        window.chrome = { runtime: {} };
                    """
                })
            except Exception:
                pass  # CDP no disponible en versiones antiguas de Chromium

            driver.get(url)

            # Muchas páginas ya traen el precio al cargar: así se evita la espera de abajo
            result = parse(BeautifulSoup(driver.page_source, "html.parser"), url)
            if result:
                return result

            # Esperar hasta que aparezca un elemento de precio (máx 25s)
            # Si no aparece ninguno, continuar igualmente con lo que haya
            try:
                WebDriverWait(driver, 25).until(
                    EC.any_of(*[
                        EC.presence_of_element_located((By.CSS_SELECTOR, sel))
                        for sel in PRICE_SELECTORS
                    ])
                )
                logger.info("js_scraper: elemento de precio detectado en el DOM")
            except Exception:
                logger.warning("js_scraper: timeout esperando precio, intentando extraer igualmente")

            # Estrategia 1: el mismo lector que la petición simple, sobre el HTML renderizado
            soup = BeautifulSoup(driver.page_source, "html.parser")
            check_not_blocked(soup)
            result = parse(soup, url)
            if result:
                return result
            if not loose:
                raise ScrapeError(NO_PRICE)

            # Estrategia 2: selectores CSS en el DOM en vivo
            price: Optional[float] = None
            currency = default_currency(url)
            for selector in PRICE_SELECTORS:
                els = driver.find_elements("css selector", selector)
                if not els:
                    continue
                content, text = els[0].get_attribute("content"), els[0].text
                try:
                    price = parse_machine_price(content) if content else parse_price(text)
                    currency = detect_currency(text, currency)
                    break
                except ValueError:
                    continue

            if price is None:
                raise ScrapeError(NO_PRICE)

            name = "Producto"
            for selector in NAME_SELECTORS:
                els = driver.find_elements("css selector", selector)
                if els:
                    name = els[0].text.strip() or name
                    break

            og_image = driver.find_elements("css selector", "meta[property='og:image']")
            image_url = og_image[0].get_attribute("content") if og_image else None

            return ScrapeResult(price=price, currency=currency, name=name, image_url=image_url)

        except ScrapeError as e:
            logger.warning(f"js_scraper: {e} en {url}")
            raise
        except Exception as e:
            logger.error(f"js_scraper falló para {url}: {e}")
            raise ScrapeError(f"fallo al abrir la página ({type(e).__name__})")
        finally:
            if driver:
                try:
                    driver.quit()
                except Exception:
                    pass
