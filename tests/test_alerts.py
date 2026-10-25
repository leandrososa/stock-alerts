import asyncio

import pytest

from bot.alerts import AlertEngine
from bot.database import AlertType


@pytest.mark.parametrize(
    "alert_type, target, price, expected",
    [
        (AlertType.ABOVE, 100.0, 101.0, True),
        (AlertType.ABOVE, 100.0, 100.0, True),
        (AlertType.ABOVE, 100.0, 99.0, False),
        (AlertType.BELOW, 100.0, 99.0, True),
        (AlertType.BELOW, 100.0, 100.0, True),
        (AlertType.BELOW, 100.0, 101.0, False),
    ],
)
def test_should_trigger(db, fake_fetcher, alert_type, target, price, expected):
    alert = db.add_alert(1, 1, "AAPL", alert_type, target)
    engine = AlertEngine(db, fake_fetcher())
    assert engine._should_trigger(alert, price) is expected


def test_check_all_alerts_triggers_and_notifies(db, fake_fetcher):
    hit_stock = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 150.0)
    miss_stock = db.add_alert(1, 1, "AAPL", AlertType.BELOW, 100.0)
    hit_crypto = db.add_alert(2, 2, "$BTC", AlertType.BELOW, 90000.0)
    no_price = db.add_alert(1, 1, "TSLA", AlertType.ABOVE, 1.0)

    engine = AlertEngine(db, fake_fetcher({"AAPL": 160.0, "$BTC": 80000.0}))
    notified = []

    async def notify(alert, price):
        notified.append((alert.id, price))

    engine.set_notification_callback(notify)
    asyncio.run(engine._check_all_alerts())

    assert sorted(notified) == sorted([(hit_stock.id, 160.0), (hit_crypto.id, 80000.0)])
    active_ids = {a.id for a in db.get_all_active_alerts()}
    assert active_ids == {miss_stock.id, no_price.id}


def test_check_all_alerts_without_alerts(db, fake_fetcher):
    engine = AlertEngine(db, fake_fetcher())
    asyncio.run(engine._check_all_alerts())  # does nothing and does not fail
