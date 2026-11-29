import time

import pytest
import requests

from config import config
from data.fetchers import PriceFetcher


@pytest.fixture(autouse=True)
def just_booted(monkeypatch):
    """Simulate a machine that started seconds ago, like a fresh CI runner.

    time.monotonic() counts from boot, so a cache keyed on it must not treat
    "never fetched" as fresh.
    """
    monkeypatch.setattr(time, "monotonic", lambda: 5.0)

DOLAR_API_RESPONSE = [
    {"casa": "oficial", "nombre": "Oficial", "compra": 1500, "venta": 1550},
    {"casa": "bolsa", "nombre": "Bolsa", "compra": 1557.4, "venta": 1563.9},
    {"casa": "contadoconliqui", "nombre": "CCL", "compra": 1649.2, "venta": 1654},
]


class FakeResponse:
    def raise_for_status(self):
        pass

    def json(self):
        return DOLAR_API_RESPONSE


def test_dollar_prices_share_one_cached_request(monkeypatch):
    calls = []

    def fake_get(url, timeout):
        calls.append(url)
        return FakeResponse()

    monkeypatch.setattr(requests, "get", fake_get)
    fetcher = PriceFetcher()

    mep = fetcher.fetch_price("USD.MEP")
    ccl = fetcher.fetch_price("dolar.ccl")

    assert (mep.price, mep.currency) == (1563.9, "ARS")
    assert ccl.price == 1654.0
    assert len(calls) == 1
    assert fetcher.fetch_multiple_prices(["USD.OFICIAL"])["USD.OFICIAL"].price == 1550
    assert len(calls) == 1


def test_dollar_rate_missing_from_api(monkeypatch):
    monkeypatch.setattr(requests, "get", lambda url, timeout: FakeResponse())
    result = PriceFetcher().fetch_price("USD.BLUE")
    assert not result.success
    assert "No dollar rate" in result.error


def test_dollar_api_down(monkeypatch):
    def fail(url, timeout):
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(requests, "get", fail)
    result = PriceFetcher().fetch_price("USD.MEP")
    assert not result.success
    assert "offline" in result.error


@pytest.mark.parametrize(
    "base_url, key_type, demo",
    [
        ("", "auto", False),
        ("https://api.coingecko.com/api/v3", "auto", True),
        # "api.coingecko.com" is a substring of the Pro host
        ("https://pro-api.coingecko.com/api/v3", "auto", False),
        ("https://PRO-API.coingecko.com/api/v3/", "auto", False),
        ("https://api.coingecko.com.example.net/api/v3", "auto", False),
        ("https://pro-api.coingecko.com/api/v3", "demo", True),
        ("https://api.coingecko.com/api/v3", "pro", False),
    ],
)
def test_demo_mode_from_base_url(monkeypatch, base_url, key_type, demo):
    monkeypatch.setattr(config, "COINGECKO_API_BASE_URL", base_url)
    monkeypatch.setattr(config, "COINGECKO_API_KEY_TYPE", key_type)
    assert PriceFetcher()._is_demo_mode() is demo


@pytest.mark.parametrize(
    "base_url, expected_kwarg",
    [
        ("https://api.coingecko.com/api/v3", "demo_api_key"),
        ("https://pro-api.coingecko.com/api/v3", "api_key"),
    ],
)
def test_coingecko_client_gets_the_right_key_kind(monkeypatch, base_url, expected_kwarg):
    import pycoingecko

    seen = []

    class FakeCoinGeckoAPI:
        def __init__(self, **kwargs):
            seen.append(kwargs)

    monkeypatch.setattr(pycoingecko, "CoinGeckoAPI", FakeCoinGeckoAPI)
    monkeypatch.setattr(config, "COINGECKO_API_KEY", "secret-key")
    monkeypatch.setattr(config, "COINGECKO_API_BASE_URL", base_url)
    monkeypatch.setattr(config, "COINGECKO_API_KEY_TYPE", "auto")

    PriceFetcher()._get_coingecko()
    assert seen == [{expected_kwarg: "secret-key", "api_base_url": base_url}]


class FakeTicker:
    def __init__(self, info=None, fast_price=None, closes=()):
        self._info, self._fast_price, self._closes = info, fast_price, closes

    @property
    def info(self):
        if isinstance(self._info, Exception):
            raise self._info
        return self._info

    @property
    def fast_info(self):
        if isinstance(self._fast_price, Exception):
            raise self._fast_price
        return {"last_price": self._fast_price}

    def history(self, period):
        import pandas as pd

        return pd.DataFrame({"Close": list(self._closes)})


def stock_fetcher(monkeypatch, ticker):
    from types import SimpleNamespace

    fetcher = PriceFetcher()
    monkeypatch.setattr(fetcher, "_get_yfinance", lambda: SimpleNamespace(Ticker=lambda s: ticker))
    return fetcher


@pytest.mark.parametrize(
    "ticker, price",
    [
        (FakeTicker(info={"currentPrice": 150.0, "currency": "USD"}), 150.0),
        # A failing quote (Yahoo 429, bad JSON) no longer skips the fallbacks
        (FakeTicker(info=ValueError("429 Too Many Requests"), fast_price=151.0), 151.0),
        (FakeTicker(info=ValueError("429"), fast_price=KeyError("x"), closes=[149.0, 152.0]), 152.0),
        # NaN from any source is not a price
        (FakeTicker(info={"currentPrice": float("nan")}, fast_price=float("nan"), closes=[153.0]), 153.0),
    ],
)
def test_stock_price_sources(monkeypatch, ticker, price):
    result = stock_fetcher(monkeypatch, ticker).fetch_stock_price("AAPL")
    assert result.success
    assert result.price == price


def test_stock_price_unavailable(monkeypatch):
    ticker = FakeTicker(info=ValueError("429 Too Many Requests"), fast_price=float("nan"), closes=[float("nan")])
    result = stock_fetcher(monkeypatch, ticker).fetch_stock_price("AAPL")
    assert not result.success
    assert "429" in result.error


def test_zero_dollar_rates_are_ignored(monkeypatch):
    class ZeroMep(FakeResponse):
        def json(self):
            return [{"casa": "bolsa", "venta": 0}, {"casa": "blue", "venta": "nan"}]

    monkeypatch.setattr(requests, "get", lambda url, timeout: ZeroMep())
    assert PriceFetcher().fetch_dollar_rates() == {}


def test_zero_change_is_kept(monkeypatch):
    ticker = FakeTicker(info={"currentPrice": 1.0, "regularMarketChangePercent": 0.0})
    assert stock_fetcher(monkeypatch, ticker).fetch_stock_price("USDT").change_24h == 0.0


def test_crypto_results_keep_the_symbol(monkeypatch):
    monkeypatch.setattr(config, "COINGECKO_API_KEY", "")
    fetcher = PriceFetcher()

    class FakeCoinGecko:
        def get_price(self, ids, **kwargs):
            return {"the-open-network": {"usd": 5.0, "usd_24h_change": 0.0}}

    monkeypatch.setattr(fetcher, "_get_coingecko", lambda: FakeCoinGecko())
    result = fetcher.fetch_price("$TON")
    assert (result.symbol, result.price, result.change_24h) == ("$TON", 5.0, 0.0)


def test_multiple_prices_are_keyed_by_the_given_symbol(monkeypatch):
    fetcher = stock_fetcher(monkeypatch, FakeTicker(info={"currentPrice": 150.0}))
    assert list(fetcher.fetch_multiple_prices(["aapl"])) == ["aapl"]
