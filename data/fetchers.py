from dataclasses import dataclass
from typing import Optional
import logging
import asyncio

from .symbols import SymbolValidator, SymbolType
from config import config

logger = logging.getLogger(__name__)


@dataclass
class PriceResult:
    symbol: str
    price: Optional[float]
    currency: str
    error: Optional[str] = None
    change_24h: Optional[float] = None

    @property
    def success(self) -> bool:
        return self.price is not None and self.error is None


class PriceFetcher:
    def __init__(self):
        self._yfinance = None
        self._coingecko = None
        self._last_crypto_fetch = {}
        self._crypto_cache_duration = 30

    def _get_yfinance(self):
        if self._yfinance is None:
            import yfinance

            self._yfinance = yfinance
        return self._yfinance

    def _get_coingecko(self):
        if self._coingecko is None:
            from pycoingecko import CoinGeckoAPI

            if config.COINGECKO_API_KEY:
                self._coingecko = CoinGeckoAPI(demo_api_key=config.COINGECKO_API_KEY)
            else:
                self._coingecko = CoinGeckoAPI()
        return self._coingecko

    def fetch_stock_price(self, symbol: str) -> PriceResult:
        try:
            yf = self._get_yfinance()
            ticker = yf.Ticker(symbol)
            info = ticker.info

            price = info.get("currentPrice") or info.get("regularMarketPrice")

            if price is None:
                fast_info = ticker.fast_info
                price = getattr(fast_info, "last_price", None)
                if price is None:
                    price = fast_info.get("last_price")

            if price is None:
                hist = ticker.history(period="1d")
                if not hist.empty:
                    price = hist["Close"].iloc[-1]

            if price is None:
                return PriceResult(
                    symbol=symbol,
                    price=None,
                    currency="USD",
                    error=f"Could not fetch price for {symbol}",
                )

            currency = info.get("currency", "USD")
            if symbol.endswith(".BA"):
                currency = "ARS"

            change = info.get("regularMarketChangePercent")

            return PriceResult(
                symbol=symbol,
                price=round(price, 4),
                currency=currency,
                change_24h=round(change, 2) if change else None,
            )

        except Exception as e:
            logger.error(f"Error fetching stock price for {symbol}: {e}")
            return PriceResult(symbol=symbol, price=None, currency="USD", error=str(e))

    def fetch_crypto_price(self, symbol: str) -> PriceResult:
        try:
            coingecko_id = SymbolValidator.get_coingecko_id(symbol)
            if not coingecko_id:
                coingecko_id = symbol.lower()

            cg = self._get_coingecko()

            data = cg.get_price(
                ids=coingecko_id, vs_currencies="usd", include_24hr_change="true"
            )

            if not data or coingecko_id not in data:
                return PriceResult(
                    symbol=symbol,
                    price=None,
                    currency="USD",
                    error=f"Could not find cryptocurrency: {symbol}",
                )

            coin_data = data[coingecko_id]
            price = coin_data.get("usd")
            change = coin_data.get("usd_24h_change")

            if price is None:
                return PriceResult(
                    symbol=symbol,
                    price=None,
                    currency="USD",
                    error=f"No price data for {symbol}",
                )

            return PriceResult(
                symbol=symbol.upper(),
                price=round(price, 8),
                currency="USD",
                change_24h=round(change, 2) if change else None,
            )

        except Exception as e:
            logger.error(f"Error fetching crypto price for {symbol}: {e}")
            return PriceResult(symbol=symbol, price=None, currency="USD", error=str(e))

    def fetch_price(self, symbol: str) -> PriceResult:
        info = SymbolValidator.identify(symbol)

        if info.symbol_type == SymbolType.CRYPTO:
            return self.fetch_crypto_price(info.coingecko_id or symbol)
        elif info.symbol_type in (SymbolType.US_STOCK, SymbolType.ARGENTINA_STOCK):
            return self.fetch_stock_price(info.normalized_symbol)
        else:
            result = self.fetch_stock_price(info.normalized_symbol)
            if result.success:
                return result
            return self.fetch_crypto_price(symbol)

    async def fetch_price_async(self, symbol: str) -> PriceResult:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self.fetch_price, symbol)

    def fetch_multiple_prices(self, symbols: list[str]) -> dict[str, PriceResult]:
        results = {}
        crypto_symbols = []
        stock_symbols = []

        for symbol in symbols:
            info = SymbolValidator.identify(symbol)
            if info.symbol_type == SymbolType.CRYPTO:
                crypto_symbols.append((symbol, info.coingecko_id or symbol.lower()))
            else:
                stock_symbols.append(info.normalized_symbol)

        if crypto_symbols:
            try:
                cg = self._get_coingecko()
                ids = [cid for _, cid in crypto_symbols]

                data = cg.get_price(
                    ids=",".join(ids), vs_currencies="usd", include_24hr_change="true"
                )

                for original_symbol, cg_id in crypto_symbols:
                    if cg_id in data:
                        coin_data = data[cg_id]
                        price = coin_data.get("usd")
                        change = coin_data.get("usd_24h_change")

                        results[original_symbol] = PriceResult(
                            symbol=original_symbol.upper(),
                            price=round(price, 8) if price else None,
                            currency="USD",
                            change_24h=round(change, 2) if change else None,
                            error=None if price else "No price data",
                        )
                    else:
                        results[original_symbol] = PriceResult(
                            symbol=original_symbol,
                            price=None,
                            currency="USD",
                            error=f"Could not find cryptocurrency: {original_symbol}",
                        )
            except Exception as e:
                logger.error(f"Error batch fetching crypto prices: {e}")
                for original_symbol, _ in crypto_symbols:
                    results[original_symbol] = PriceResult(
                        symbol=original_symbol, price=None, currency="USD", error=str(e)
                    )

        for symbol in stock_symbols:
            results[symbol] = self.fetch_stock_price(symbol)

        return results
