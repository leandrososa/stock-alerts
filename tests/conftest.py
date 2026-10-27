import pytest

from bot.database import Database
from data.fetchers import PriceResult


class FakeFetcher:
    """Price fetcher that returns fixed prices instead of calling the APIs."""

    def __init__(self, prices: dict[str, float] | None = None, currency: str = "USD"):
        self.prices = prices or {}
        self.currency = currency

    def _result(self, symbol: str) -> PriceResult:
        price = self.prices.get(symbol)
        if price is None:
            return PriceResult(symbol, None, self.currency, error=f"No price for {symbol}")
        return PriceResult(symbol, price, self.currency)

    def fetch_price(self, symbol: str) -> PriceResult:
        return self._result(symbol)

    def fetch_stock_price(self, symbol: str) -> PriceResult:
        return self._result(symbol)

    async def fetch_price_async(self, symbol: str) -> PriceResult:
        return self._result(symbol)

    def fetch_multiple_prices(self, symbols: list[str]) -> dict[str, PriceResult]:
        return {s: self._result(s) for s in symbols}


@pytest.fixture
def db(tmp_path):
    return Database(str(tmp_path / "alerts.db"))


@pytest.fixture
def fake_fetcher():
    return FakeFetcher
