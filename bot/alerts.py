import asyncio
import logging
from datetime import datetime, timedelta
from typing import Callable, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from .database import Database, Alert, AlertType
from data.fetchers import PriceFetcher, PriceResult
from data.symbols import SymbolValidator, SymbolType
from config import config
from redaction import redact

logger = logging.getLogger(__name__)

# Stop retrying a notification that could not be sent for this long.
PENDING_NOTIFICATION_MAX_AGE = timedelta(hours=24)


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
            # Check right away after a restart instead of waiting a full interval
            next_run_time=datetime.now(),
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

            if symbols:
                logger.debug(f"Checking alerts for {len(symbols)} symbols")
                prices = await self._fetch_prices_batch(symbols)

                for alert in self.db.get_all_active_alerts():
                    result = prices.get(alert.symbol)
                    if result is None or not result.success:
                        continue

                    if not alert.armed:
                        if self._should_rearm(alert, result.price):
                            self.db.arm_alert(alert.id)
                            logger.info(f"Re-armed alert {alert.id}")
                    elif self._should_trigger(alert, result.price):
                        self._trigger_alert(alert, result.price)

            await self._send_pending_notifications()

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
                        symbol=symbol, price=None, currency="USD", error=redact(str(e))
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
                        symbol=symbol, price=None, currency="USD", error=redact(str(e))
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

    def _trigger_alert(self, alert: Alert, current_price: float):
        """Mark the alert as fired and queue its notification in the database."""
        logger.info(f"Triggering alert {alert.id}: {alert.symbol} at {current_price}")

        if alert.repeat:
            self.db.disarm_alert(alert.id, current_price)
        else:
            self.db.deactivate_alert(alert.id, current_price)

    async def _send_pending_notifications(self):
        """Send the messages of fired alerts.

        A message stays pending in the database until it is sent, so a restart
        or a Telegram error doesn't lose it: it is retried on the next check.
        """
        if not self.notification_callback:
            return

        for alert in self.db.get_pending_notifications():
            if datetime.utcnow() - alert.triggered_at > PENDING_NOTIFICATION_MAX_AGE:
                logger.warning(
                    f"Giving up on the notification for alert {alert.id}: "
                    f"not sent since {alert.triggered_at:%Y-%m-%d %H:%M} UTC"
                )
                self.db.clear_pending_notification(alert.id)
                continue

            try:
                await self.notification_callback(alert, alert.pending_price)
            except Exception as e:
                logger.warning(
                    f"Could not send the notification for alert {alert.id}, "
                    f"will retry: {e}"
                )
                continue

            self.db.clear_pending_notification(alert.id)

    def check_price_now(self, symbol: str) -> PriceResult:
        return self.fetcher.fetch_price(symbol)

    async def check_price_now_async(self, symbol: str) -> PriceResult:
        return await self.fetcher.fetch_price_async(symbol)

    def get_status(self) -> dict:
        stats = self.db.get_stats()
        stats["engine_running"] = self._running
        stats["check_interval"] = config.CHECK_INTERVAL_SECONDS
        return stats
