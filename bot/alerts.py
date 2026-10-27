import asyncio
import logging
from datetime import datetime
from typing import Callable, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from .database import Database, Alert, AlertType
from data.fetchers import PriceFetcher, PriceResult
from data.symbols import SymbolValidator, SymbolType
from config import config

logger = logging.getLogger(__name__)


class AlertEngine:
    def __init__(self, database: Database, price_fetcher: PriceFetcher):
        self.db = database
        self.fetcher = price_fetcher
        self.scheduler = AsyncIOScheduler()
        self.notification_callback: Optional[Callable] = None
        self._running = False
        self._price_cache: dict[str, tuple[float, datetime]] = {}
        self._cache_duration_seconds = 30

    def set_notification_callback(self, callback: Callable):
        self.notification_callback = callback

    async def start(self):
        if self._running:
            return

        self.scheduler.add_job(
            self._check_all_alerts,
            IntervalTrigger(seconds=config.CHECK_INTERVAL_SECONDS),
            id="alert_checker",
            replace_existing=True,
        )

        self.scheduler.start()
        self._running = True
        logger.info(
            f"Alert engine started (interval: {config.CHECK_INTERVAL_SECONDS}s)"
        )

    async def stop(self):
        if self._running:
            self.scheduler.shutdown(wait=False)
            self._running = False
            logger.info("Alert engine stopped")

    async def _check_all_alerts(self):
        try:
            symbols = self.db.get_unique_symbols()

            if not symbols:
                return

            logger.debug(f"Checking alerts for {len(symbols)} symbols")

            prices = await self._fetch_prices_batch(symbols)

            alerts = self.db.get_all_active_alerts()

            triggered = []

            for alert in alerts:
                if alert.symbol not in prices:
                    continue

                result = prices[alert.symbol]
                if not result.success:
                    continue

                if not alert.armed:
                    if self._should_rearm(alert, result.price):
                        self.db.arm_alert(alert.id)
                        logger.info(f"Re-armed alert {alert.id}")
                elif self._should_trigger(alert, result.price):
                    triggered.append((alert, result.price))

            for alert, price in triggered:
                await self._trigger_alert(alert, price)

        except Exception as e:
            logger.error(f"Error checking alerts: {e}", exc_info=True)

    async def _fetch_prices_batch(self, symbols: list[str]) -> dict[str, PriceResult]:
        results = {}

        crypto_symbols = []
        other_symbols = []

        for symbol in symbols:
            info = SymbolValidator.identify(symbol)
            if info.symbol_type == SymbolType.CRYPTO:
                crypto_symbols.append(symbol)
            else:
                other_symbols.append(symbol)

        if other_symbols:
            loop = asyncio.get_event_loop()
            for symbol in other_symbols:
                try:
                    result = await loop.run_in_executor(
                        None, self.fetcher.fetch_price, symbol
                    )
                    results[symbol] = result
                except Exception as e:
                    logger.error(f"Error fetching {symbol}: {e}")
                    results[symbol] = PriceResult(
                        symbol=symbol, price=None, currency="USD", error=str(e)
                    )

        if crypto_symbols:
            loop = asyncio.get_event_loop()
            try:
                batch_results = await loop.run_in_executor(
                    None, self.fetcher.fetch_multiple_prices, crypto_symbols
                )
                results.update(batch_results)
            except Exception as e:
                logger.error(f"Error batch fetching crypto: {e}")
                for symbol in crypto_symbols:
                    results[symbol] = PriceResult(
                        symbol=symbol, price=None, currency="USD", error=str(e)
                    )

        return results

    def _should_trigger(self, alert: Alert, current_price: float) -> bool:
        return alert.alert_type.is_met(alert.target_price, current_price)

    def _should_rearm(self, alert: Alert, current_price: float) -> bool:
        margin = config.REARM_MARGIN_PERCENT / 100
        if alert.alert_type == AlertType.ABOVE:
            return current_price < alert.target_price * (1 - margin)
        else:
            return current_price > alert.target_price * (1 + margin)

    async def _trigger_alert(self, alert: Alert, current_price: float):
        logger.info(f"Triggering alert {alert.id}: {alert.symbol} at {current_price}")

        if alert.repeat:
            self.db.disarm_alert(alert.id)
        else:
            self.db.deactivate_alert(alert.id)

        if self.notification_callback:
            await self.notification_callback(alert, current_price)

    def check_price_now(self, symbol: str) -> PriceResult:
        return self.fetcher.fetch_price(symbol)

    async def check_price_now_async(self, symbol: str) -> PriceResult:
        return await self.fetcher.fetch_price_async(symbol)

    def get_status(self) -> dict:
        stats = self.db.get_stats()
        stats["engine_running"] = self._running
        stats["check_interval"] = config.CHECK_INTERVAL_SECONDS
        return stats
