from unittest.mock import patch, MagicMock
from app.scrapers.base import ScrapeResult
from app.scrapers import scraper_for


def test_scrape_result_dataclass():
    r = ScrapeResult(price=29.99, currency="EUR", name="Producto", image_url=None)
    assert r.price == 29.99


def test_scraper_for_amazon():
    from app.scrapers.amazon import scrape as amazon_scrape
    assert scraper_for("https://www.amazon.es/dp/B08N5WRWNW") == amazon_scrape


def test_scraper_for_mediamarkt():
    from app.scrapers.mediamarkt import scrape as mm_scrape
    assert scraper_for("https://www.mediamarkt.es/es/product/_auriculares.html") == mm_scrape


def test_scraper_for_pccomponentes():
    from app.scrapers.pccomponentes import scrape as pc_scrape
    assert scraper_for("https://www.pccomponentes.com/producto") == pc_scrape


def test_scraper_for_unknown_uses_generic():
    from app.scrapers.generic import scrape as generic_scrape
    assert scraper_for("https://www.tiendarara.com/producto") == generic_scrape


@patch("app.scrapers.base.requests.get")
def test_amazon_scraper_parses_price(mock_get):
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.text = """
    <html><body>
    <span id="productTitle">Teclado Mecánico</span>
    <div id="corePrice_feature_div"><span class="a-price"><span class="a-offscreen">49,99 €</span></span></div>
    <img id="landingImage" src="https://img.example.com/teclado.jpg"/>
    </body></html>
    """
    mock_get.return_value = mock_response
    from app.scrapers.amazon import scrape
    result = scrape("https://www.amazon.es/dp/XXXXX")
    assert result is not None
    assert result.price == 49.99
    assert "Teclado" in result.name


@patch("app.scrapers.base.requests.get")
def test_mediamarkt_jsonld(mock_get):
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.text = """
    <html><head>
    <script type="application/ld+json">
    {"@type": "Product", "name": "TV Samsung", "offers": {"price": "599.99", "priceCurrency": "EUR"}, "image": "https://img.com/tv.jpg"}
    </script>
    </head><body></body></html>
    """
    mock_get.return_value = mock_response
    from app.scrapers.mediamarkt import scrape
    result = scrape("https://www.mediamarkt.es/es/product/tv.html")
    assert result is not None
    assert result.price == 599.99
    assert result.name == "TV Samsung"


@patch("app.scrapers.base.requests.get")
def test_generic_scraper_jsonld(mock_get):
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.text = """
    <html><head>
    <script type="application/ld+json">
    {"@type": "Product", "name": "Cámara Sony", "offers": {"price": "349.99"}, "image": "https://img.com/cam.jpg"}
    </script>
    </head><body></body></html>
    """
    mock_get.return_value = mock_response
    from app.scrapers.generic import scrape
    result = scrape("https://www.tiendarara.com/producto")
    assert result is not None
    assert result.price == 349.99
    assert result.name == "Cámara Sony"


@patch("app.scrapers.base.requests.get")
def test_generic_scraper_itemprop(mock_get):
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.text = """
    <html><body>
    <h1 itemprop="name">Ratón gaming</h1>
    <span itemprop="price" content="29.99">29,99 €</span>
    </body></html>
    """
    mock_get.return_value = mock_response
    from app.scrapers.generic import scrape
    result = scrape("https://www.tiendarara.com/raton")
    assert result is not None
    assert result.price == 29.99


# ─── Lectura de precios, segundo intento con el navegador y motivos de fallo ──
import json

import pytest
from bs4 import BeautifulSoup

from app.scrapers import amazon, ebay, extract, js_scraper, mediamarkt
from app.scrapers.base import (
    BLOCKED, NO_PRICE, ProductUnavailable, ScrapeError, detect_currency, parse_machine_price, parse_price,
)

AMAZON = "https://www.amazon.es/dp/X"
MM = "https://www.mediamarkt.es/p.html"


def _soup(html):
    return BeautifulSoup(html, "html.parser")


def _jsonld(**data):
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


def _response(monkeypatch, status=200, html=""):
    monkeypatch.setattr(
        "app.scrapers.base.requests.get", lambda *a, **k: MagicMock(status_code=status, text=html)
    )


def _browser(monkeypatch, outcome):
    calls = []

    def fake(url, parse, loose):
        calls.append(loose)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(js_scraper, "scrape", fake)
    return calls


@pytest.mark.parametrize("text,expected", [
    ("49,99 €", 49.99), ("1.299,99 €", 1299.99), ("$1,299.99", 1299.99), ("1.299 €", 1299.0),
    ("1.299.000 €", 1299000.0), ("1 299,50 €", 1299.5), ("19.9", 19.9), ("0,125 €", 0.125),
    ("29,99 € antes 39,99 €", 29.99), ("599,– €", 599.0),
])
def test_parse_price(text, expected):
    assert parse_price(text) == expected


@pytest.mark.parametrize("text", ["", "Agotado", "0,00 €"])
def test_parse_price_rejects_non_prices(text):
    with pytest.raises(ValueError):
        parse_price(text)


def test_machine_price_dot_is_always_decimal():
    assert parse_machine_price("1299.990") == 1299.99
    assert parse_machine_price(349) == 349.0


def test_detect_currency():
    assert detect_currency("$12.00", "EUR") == "USD"
    assert detect_currency("12,00", "EUR") == "EUR"


def test_amazon_ignores_prices_of_other_products():
    result = amazon.parse(_soup("""
        <div class="a-carousel"><span class="a-price"><span class="a-offscreen">5,00 €</span></span></div>
        <span id="productTitle">Teclado</span>
        <div id="corePrice_feature_div">
          <span class="a-price a-text-price"><span class="a-offscreen">89,99 €</span></span>
          <span class="a-price"><span class="a-offscreen">49,99 €</span></span>
        </div>"""), AMAZON)
    assert (result.price, result.currency) == (49.99, "EUR")


def test_amazon_reads_whole_and_fraction_when_offscreen_is_empty():
    result = amazon.parse(_soup("""
        <div id="corePriceDisplay_desktop_feature_div"><span class="a-price priceToPay">
          <span class="a-offscreen"> </span>
          <span><span class="a-price-whole">1.049<span>,</span></span><span class="a-price-fraction">90</span>
          <span class="a-price-symbol">€</span></span></span></div>"""), AMAZON)
    assert result.price == 1049.9


def test_amazon_com_is_in_dollars():
    html = '<div id="corePrice_feature_div"><span class="a-offscreen">$1,049.90</span></div>'
    result = amazon.parse(_soup(html), "https://www.amazon.com/dp/X")
    assert (result.price, result.currency) == (1049.9, "USD")


def test_amazon_only_other_products_gives_no_price():
    assert amazon.parse(_soup('<div class="sponsored"><span class="a-offscreen">5,00 €</span></div>'), AMAZON) is None


def test_amazon_unavailable_does_not_open_browser(monkeypatch):
    _response(monkeypatch, html='<div id="availability"><span>No disponible.</span></div>')
    calls = _browser(monkeypatch, ScrapeError("x"))
    with pytest.raises(ProductUnavailable):
        amazon.scrape(AMAZON)
    assert calls == []


def test_blocked_shop_falls_back_to_browser(monkeypatch):
    _response(monkeypatch, status=403)
    ok = ScrapeResult(10.0, "EUR", "P", None)
    calls = _browser(monkeypatch, ok)
    assert mediamarkt.scrape(MM) is ok
    assert calls == [False]  # sin selectores genéricos: podrían leer el precio de otro producto


def test_unknown_shop_uses_loose_browser_search(monkeypatch):
    _response(monkeypatch, html="<h1>P</h1>")
    calls = _browser(monkeypatch, ScrapeResult(10.0, "EUR", "P", None))
    scraper_for("https://tienda.example/p")("https://tienda.example/p")
    assert calls == [True]


def test_failure_reason_explains_both_attempts(monkeypatch):
    _response(monkeypatch, status=403)
    _browser(monkeypatch, ScrapeError(BLOCKED))
    with pytest.raises(ScrapeError) as e:
        mediamarkt.scrape(MM)
    assert "error 403" in str(e.value) and "captcha" in str(e.value)


def test_captcha_page_is_reported_as_blocked(monkeypatch):
    _response(monkeypatch, html="<title>Just a moment...</title>")
    _browser(monkeypatch, ScrapeError(BLOCKED))
    with pytest.raises(ScrapeError) as e:
        mediamarkt.scrape(MM)
    assert str(e.value) == BLOCKED


def test_page_without_price(monkeypatch):
    _response(monkeypatch, html="<h1>P</h1>")
    _browser(monkeypatch, ScrapeError(NO_PRICE))
    with pytest.raises(ScrapeError) as e:
        mediamarkt.scrape(MM)
    assert str(e.value) == NO_PRICE


@pytest.mark.parametrize("image", ["https://i/a.jpg", ["https://i/a.jpg"], [{"url": "https://i/a.jpg"}]])
def test_jsonld_image_is_always_a_string(image):
    soup = _soup(_jsonld(**{"@type": "Product", "name": "P", "image": image, "offers": {"price": "10"}}))
    assert extract.from_jsonld(soup, MM).image_url == "https://i/a.jpg"


def test_jsonld_graph_offer_list_and_currency():
    soup = _soup(_jsonld(**{"@graph": [
        {"@type": "BreadcrumbList"},
        {"@type": ["Product", "Thing"], "name": "P", "offers": [{"price": 12.5, "priceCurrency": "gbp"}]},
    ]}))
    result = extract.from_jsonld(soup, MM)
    assert (result.price, result.currency) == (12.5, "GBP")


def test_ebay_selectors_and_dollars():
    result = ebay.parse(_soup("""<h1 class="x-item-title__mainTitle">Reloj</h1>
        <div class="x-price-primary"><span>US $1,250.00</span></div>"""), "https://www.ebay.com/itm/1")
    assert (result.name, result.price, result.currency) == ("Reloj", 1250.0, "USD")
