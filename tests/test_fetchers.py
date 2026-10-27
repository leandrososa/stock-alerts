import time

import pytest
import requests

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
