from dataclasses import dataclass
from typing import Optional
import logging
import asyncio
import math
import threading
import time
from urllib.parse import urlparse

from .symbols import SymbolValidator, SymbolType, DOLLAR_RATES, DOLLAR_PREFIX
from config import config
from redaction import redact

logger = logging.getLogger(__name__)


def _coingecko_host_kind(base_url: Optional[str]) -> Optional[str]:
    """Tell a Demo base URL from a Pro one by its exact host.

    A substring test cannot work: "api.coingecko.com" is part of
    "pro-api.coingecko.com".
    """
    if not base_url:
        return None
    host = (urlparse(base_url.strip()).hostname or "").lower()
    if host == "api.coingecko.com":
        return "demo"
    if host == "pro-api.coingecko.com":
        return "pro"
    return None


def _positive(value) -> Optional[float]:
    """The value as a float if it is a usable price: finite and above zero."""
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price if math.isfinite(price) and price > 0 else None


DOLAR_API_URL = "https://dolarapi.com/v1/dolares"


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
        # Prices are fetched from several executor threads at once.
        self._lock = threading.Lock()
        self._dollar_rates: dict[str, float] = {}
        self._dollar_rates_at: Optional[float] = None  # time.monotonic()
        self._dollar_cache_seconds = 60

    def _get_yfinance(self):
        if self._yfinance is None:
            import yfinance

            self._yfinance = yfinance
        return self._yfinance

    def _get_coingecko(self):
        with self._lock:
            return self._get_coingecko_locked()

    def _get_coingecko_locked(self):
        if self._coingecko is None:
            from pycoingecko import CoinGeckoAPI

            if config.COINGECKO_API_KEY:
                base_url = config.COINGECKO_API_BASE_URL.strip() or None
                key_type = (config.COINGECKO_API_KEY_TYPE or "auto").strip().lower()

                def _try_init(kwargs: dict) -> CoinGeckoAPI:
                    if base_url:
                        try:
                            return CoinGeckoAPI(**{**kwargs, "api_base_url": base_url})
                        except TypeError:
                            return CoinGeckoAPI(**kwargs)
                    return CoinGeckoAPI(**kwargs)

                def _init_with_fallbacks(order: list[dict]) -> CoinGeckoAPI:
                    last_error = None
                    for kwargs in order:
                        try:
                            return _try_init(kwargs)
                        except TypeError as exc:
                            last_error = exc
                    raise last_error or TypeError("Unsupported CoinGeckoAPI signature")

                if key_type == "demo":
                    order = [{"demo_api_key": config.COINGECKO_API_KEY}]
                elif key_type == "pro":
                    order = [{"api_key": config.COINGECKO_API_KEY}]
                else:
                    if _coingecko_host_kind(base_url) == "demo":
                        order = [{"demo_api_key": config.COINGECKO_API_KEY}]
                    else:
                        order = [{"api_key": config.COINGECKO_API_KEY}]

                try:
                    self._coingecko = _init_with_fallbacks(order)
                except TypeError:
                    # Older/newer pycoingecko variants may use demo_api_key.
                    self._coingecko = _init_with_fallbacks(
                        [{"api_key": config.COINGECKO_API_KEY}]
                    )
            else:
                self._coingecko = CoinGeckoAPI()
        return self._coingecko

    def _is_demo_mode(self) -> bool:
        key_type = (config.COINGECKO_API_KEY_TYPE or "auto").strip().lower()
        base_url = config.COINGECKO_API_BASE_URL.strip().lower()
        if key_type == "demo":
            return True
        if key_type == "pro":
            return False
        return _coingecko_host_kind(base_url) == "demo"

    def _demo_base_url(self) -> str:
        base_url = config.COINGECKO_API_BASE_URL.strip()
        if not base_url:
            base_url = "https://api.coingecko.com/api/v3"
        return base_url.rstrip("/")

    def _fetch_crypto_price_demo(self, symbol: str, coingecko_id: str) -> PriceResult:
        try:
            import requests

            url = f"{self._demo_base_url()}/simple/price"
            params = {
                "ids": coingecko_id,
                "vs_currencies": "usd",
                "include_24hr_change": "true",
            }
            headers = {}
            if config.COINGECKO_API_KEY:
                headers["x-cg-demo-api-key"] = config.COINGECKO_API_KEY

            response = requests.get(url, params=params, headers=headers, timeout=30)
            if response.status_code in (401, 403) and config.COINGECKO_API_KEY:
                params["x_cg_demo_api_key"] = config.COINGECKO_API_KEY
                response = requests.get(url, params=params, timeout=30)
            response.raise_for_status()

            data = response.json()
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
                change_24h=round(change, 2) if change is not None else None,
            )
        except Exception as e:
            logger.error(f"Error fetching crypto price for {symbol}: {e}")
            return PriceResult(symbol=symbol, price=None, currency="USD", error=redact(str(e)))

    def _fetch_multiple_prices_demo(self, crypto_symbols: list[tuple[str, str]]) -> dict[str, PriceResult]:
        results = {}
        try:
            import requests

            url = f"{self._demo_base_url()}/simple/price"
            ids = [cid for _, cid in crypto_symbols]
            params = {
                "ids": ",".join(ids),
                "vs_currencies": "usd",
                "include_24hr_change": "true",
            }
            headers = {}
            if config.COINGECKO_API_KEY:
                headers["x-cg-demo-api-key"] = config.COINGECKO_API_KEY

            response = requests.get(url, params=params, headers=headers, timeout=30)
            if response.status_code in (401, 403) and config.COINGECKO_API_KEY:
                params["x_cg_demo_api_key"] = config.COINGECKO_API_KEY
                response = requests.get(url, params=params, timeout=30)
            response.raise_for_status()

            data = response.json()
            for original_symbol, cg_id in crypto_symbols:
                if cg_id in data:
                    coin_data = data[cg_id]
                    price = coin_data.get("usd")
                    change = coin_data.get("usd_24h_change")
                    results[original_symbol] = PriceResult(
                        symbol=original_symbol.upper(),
                        price=round(price, 8) if price is not None else None,
                        currency="USD",
                        change_24h=round(change, 2) if change is not None else None,
                        error=None if price is not None else "No price data",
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
                    symbol=original_symbol, price=None, currency="USD", error=redact(str(e))
                )
        return results

    def fetch_stock_price(self, symbol: str) -> PriceResult:
        """Price from Yahoo Finance: the quote, else fast_info, else today's
        close. Each source is tried even if the ones before it fail."""
        try:
            ticker = self._get_yfinance().Ticker(symbol)
        except Exception as e:
            logger.error(f"Error fetching stock price for {symbol}: {e}")
            return PriceResult(symbol=symbol, price=None, currency="USD", error=redact(str(e)))

        errors: list[Exception] = []

        def attempt(read):
            try:
                return read()
            except Exception as e:
                errors.append(e)
                return None

        info = attempt(lambda: ticker.info) or {}
        price = _positive(info.get("currentPrice")) or _positive(
            info.get("regularMarketPrice")
        )
        if price is None:
            price = attempt(lambda: _positive(ticker.fast_info["last_price"]))
        if price is None:
            hist = attempt(lambda: ticker.history(period="1d"))
            if hist is not None and not hist.empty:
                price = _positive(hist["Close"].iloc[-1])

        if price is None:
            if errors:
                logger.error(f"Error fetching stock price for {symbol}: {errors[-1]}")
                error = redact(str(errors[-1]))
            else:
                error = f"Could not fetch price for {symbol}"
            return PriceResult(symbol=symbol, price=None, currency="USD", error=error)

        currency = info.get("currency", "USD")
        if symbol.endswith(".BA"):
            currency = "ARS"

        change = info.get("regularMarketChangePercent")

        return PriceResult(
            symbol=symbol,
            price=round(price, 4),
            currency=currency,
            change_24h=round(change, 2) if change is not None else None,
        )

    def fetch_crypto_price(self, symbol: str) -> PriceResult:
        try:
            coingecko_id = SymbolValidator.get_coingecko_id(symbol)
            if not coingecko_id:
                coingecko_id = symbol.lower()

            if self._is_demo_mode() and config.COINGECKO_API_KEY:
                return self._fetch_crypto_price_demo(symbol, coingecko_id)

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
                change_24h=round(change, 2) if change is not None else None,
            )

        except Exception as e:
            logger.error(f"Error fetching crypto price for {symbol}: {e}")
            return PriceResult(symbol=symbol, price=None, currency="USD", error=redact(str(e)))

    def fetch_dollar_rates(self) -> dict[str, float]:
        """Sell prices in ARS by dolarapi "casa" (oficial, blue, bolsa...)."""
        with self._lock:
            if (
                self._dollar_rates_at is not None
                and time.monotonic() - self._dollar_rates_at < self._dollar_cache_seconds
            ):
                return self._dollar_rates

            import requests

            response = requests.get(DOLAR_API_URL, timeout=15)
            response.raise_for_status()
            rates = {}
            for item in response.json():
                # A 0 or missing rate would trigger "below" alerts and break
                # the US$ conversion of Argentine stocks.
                price = _positive(item.get("venta"))
                if price is not None:
                    rates[item["casa"]] = price
            self._dollar_rates = rates
            self._dollar_rates_at = time.monotonic()
            return self._dollar_rates

    def fetch_dollar_price(self, symbol: str) -> PriceResult:
        """Price of an Argentine dollar rate such as USD.MEP, in ARS."""
        name = symbol.upper().removeprefix(DOLLAR_PREFIX)
        casa = DOLLAR_RATES[name][0] if name in DOLLAR_RATES else None
        try:
            price = self.fetch_dollar_rates().get(casa)
        except Exception as e:
            logger.error(f"Error fetching dollar rates: {e}")
            return PriceResult(symbol=symbol, price=None, currency="ARS", error=redact(str(e)))

        if price is None:
            return PriceResult(
                symbol=symbol,
                price=None,
                currency="ARS",
                error=f"No dollar rate for {symbol}",
            )
        return PriceResult(symbol=symbol, price=price, currency="ARS")

    def fetch_price(self, symbol: str) -> PriceResult:
        info = SymbolValidator.identify(symbol)

        if info.symbol_type == SymbolType.DOLLAR:
            return self.fetch_dollar_price(info.normalized_symbol)
        if info.symbol_type == SymbolType.CRYPTO:
            # The symbol, not the CoinGecko ID, so results and errors say $TON
            # rather than THE-OPEN-NETWORK. fetch_crypto_price looks up the ID.
            return self.fetch_crypto_price(symbol)
        elif info.symbol_type in (SymbolType.US_STOCK, SymbolType.ARGENTINA_STOCK):
            return self.fetch_stock_price(info.normalized_symbol)
        else:
            result = self.fetch_stock_price(info.normalized_symbol)
            if result.success:
                return result
            return self.fetch_crypto_price(symbol)

    async def fetch_price_async(self, symbol: str) -> PriceResult:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.fetch_price, symbol)

    def fetch_multiple_prices(self, symbols: list[str]) -> dict[str, PriceResult]:
        results = {}
        crypto_symbols = []
        stock_symbols = []

        for symbol in symbols:
            info = SymbolValidator.identify(symbol)
            if info.symbol_type == SymbolType.CRYPTO:
                crypto_symbols.append((symbol, info.coingecko_id or symbol.lower()))
            elif info.symbol_type == SymbolType.DOLLAR:
                results[symbol] = self.fetch_dollar_price(info.normalized_symbol)
            else:
                stock_symbols.append((symbol, info.normalized_symbol))

        if crypto_symbols:
            try:
                demo_used = False
                if self._is_demo_mode() and config.COINGECKO_API_KEY:
                    results.update(self._fetch_multiple_prices_demo(crypto_symbols))
                    demo_used = True

                if not demo_used:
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
                                price=round(price, 8) if price is not None else None,
                                currency="USD",
                                change_24h=round(change, 2) if change is not None else None,
                                error=None if price is not None else "No price data",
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
                        symbol=original_symbol, price=None, currency="USD", error=redact(str(e))
                    )

        # Keyed by the caller's symbol, like crypto and dollar results.
        for symbol, normalized in stock_symbols:
            results[symbol] = self.fetch_stock_price(normalized)

        return results
