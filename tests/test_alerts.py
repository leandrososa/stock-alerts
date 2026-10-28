import asyncio
import sqlite3
from datetime import datetime, timedelta

import pytest

from bot.alerts import AlertEngine
from bot.database import AlertType, Database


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


def run_check(engine):
    asyncio.run(engine._check_all_alerts())


def test_repeating_alert_fires_again_after_crossing_back(db, fake_fetcher):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0, repeat=True)
    fetcher = fake_fetcher({"AAPL": 101.0})
    engine = AlertEngine(db, fetcher)
    notified = []

    async def notify(alert, price):
        notified.append(price)

    engine.set_notification_callback(notify)

    run_check(engine)  # crosses: fires and disarms
    assert notified == [101.0]
    stored = db.get_alert(alert.id)
    assert stored.is_active and not stored.armed

    fetcher.prices["AAPL"] = 102.0
    run_check(engine)  # still above: no new message
    fetcher.prices["AAPL"] = 99.5
    run_check(engine)  # back below, but within the 1% margin: stays disarmed
    assert not db.get_alert(alert.id).armed

    fetcher.prices["AAPL"] = 98.0
    run_check(engine)  # moved back far enough: re-armed, not fired
    assert db.get_alert(alert.id).armed
    assert notified == [101.0]

    fetcher.prices["AAPL"] = 100.5
    run_check(engine)  # crosses again: fires again
    assert notified == [101.0, 100.5]


def test_rearmed_one_shot_alert_fires_once_more(db, fake_fetcher):
    alert = db.add_alert(1, 1, "AAPL", AlertType.BELOW, 100.0)
    fetcher = fake_fetcher({"AAPL": 95.0})
    engine = AlertEngine(db, fetcher)
    notified = []

    async def notify(alert, price):
        notified.append(price)

    engine.set_notification_callback(notify)
    run_check(engine)
    assert not db.get_alert(alert.id).is_active

    db.rearm_alert(alert.id)  # the "Re-arm" button
    run_check(engine)  # price is still below: waits instead of firing again
    assert notified == [95.0]

    fetcher.prices["AAPL"] = 105.0
    run_check(engine)  # back above: armed
    fetcher.prices["AAPL"] = 99.0
    run_check(engine)  # crosses again: fires and deactivates
    assert notified == [95.0, 99.0]
    assert not db.get_alert(alert.id).is_active


def test_dollar_alerts_use_fetch_price(db, fake_fetcher):
    alert = db.add_alert(1, 1, "USD.MEP", AlertType.ABOVE, 1500.0)
    engine = AlertEngine(db, fake_fetcher({"USD.MEP": 1563.9}, currency="ARS"))
    notified = []

    async def notify(alert, price):
        notified.append((alert.id, price))

    engine.set_notification_callback(notify)
    run_check(engine)
    assert notified == [(alert.id, 1563.9)]


def test_failed_notification_is_retried_without_firing_again(db, fake_fetcher):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    engine = AlertEngine(db, fake_fetcher({"AAPL": 101.0}))
    sent = []
    telegram_up = False

    async def notify(alert, price):
        if not telegram_up:
            raise ConnectionError("Telegram is down")
        sent.append((alert.id, price))

    engine.set_notification_callback(notify)
    run_check(engine)  # fires, but the message can't be sent
    assert sent == []
    assert not db.get_alert(alert.id).is_active
    assert db.get_alert(alert.id).pending_price == 101.0

    telegram_up = True
    engine.fetcher.prices["AAPL"] = 90.0  # price moved on; the message keeps the fired price
    run_check(engine)
    assert sent == [(alert.id, 101.0)]
    assert db.get_pending_notifications() == []

    run_check(engine)  # sent once only
    assert sent == [(alert.id, 101.0)]


def test_notification_survives_restart(tmp_path, fake_fetcher):
    path = str(tmp_path / "alerts.db")
    db = Database(path)
    alert = db.add_alert(1, 1, "$BTC", AlertType.BELOW, 90000.0)

    async def crash(alert, price):
        raise ConnectionError("bot stopped before sending")

    engine = AlertEngine(db, fake_fetcher({"$BTC": 89000.0}))
    engine.set_notification_callback(crash)
    run_check(engine)

    # Restart: new database and engine on the same file, price back above target
    sent = []

    async def notify(alert, price):
        sent.append((alert.id, price))

    engine = AlertEngine(Database(path), fake_fetcher({"$BTC": 95000.0}))
    engine.set_notification_callback(notify)
    run_check(engine)
    assert sent == [(alert.id, 89000.0)]


def test_old_pending_notifications_are_dropped(db, fake_fetcher):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    db.deactivate_alert(alert.id, 101.0)
    conn = sqlite3.connect(db.db_path)
    conn.execute(
        "UPDATE alerts SET triggered_at = ? WHERE id = ?",
        ((datetime.utcnow() - timedelta(hours=25)).isoformat(), alert.id),
    )
    conn.commit()
    conn.close()

    sent = []

    async def notify(alert, price):
        sent.append(alert.id)

    engine = AlertEngine(db, fake_fetcher())
    engine.set_notification_callback(notify)
    run_check(engine)
    assert sent == []
    assert db.get_pending_notifications() == []
