import asyncio
import sqlite3
from datetime import timedelta

import pytest

from bot.alerts import AlertEngine
from bot.database import AlertType, Database, utcnow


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
        ((utcnow() - timedelta(hours=25)).isoformat(), alert.id),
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


def fire(db, *alerts):
    for alert in alerts:
        db.deactivate_alert(alert.id, alert.target_price)


def test_retry_after_pauses_notifications(db, fake_fetcher):
    from telegram.error import RetryAfter

    first = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    second = db.add_alert(2, 2, "AAPL", AlertType.ABOVE, 100.0)
    fire(db, first, second)

    engine = AlertEngine(db, fake_fetcher())
    attempts = []
    flooded = True

    async def notify(alert, price):
        attempts.append(alert.id)
        if flooded:
            raise RetryAfter(30)

    engine.set_notification_callback(notify)
    run_check(engine)
    assert attempts == [first.id]  # stopped at the first RetryAfter

    run_check(engine)  # still inside the 30 s
    assert attempts == [first.id]

    flooded = False
    engine._send_paused_until = 0.0  # the 30 s are over
    run_check(engine)
    assert attempts == [first.id, first.id, second.id]
    assert db.get_pending_notifications() == []


def test_notifications_to_one_chat_are_paced(db, fake_fetcher):
    import time

    alerts = [db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0) for _ in range(3)]
    other_chat = db.add_alert(2, 2, "AAPL", AlertType.ABOVE, 100.0)
    fire(db, *alerts, other_chat)

    engine = AlertEngine(db, fake_fetcher())
    engine.same_chat_send_interval = 0.1
    sent = {}

    async def notify(alert, price):
        sent.setdefault(alert.chat_id, []).append(time.monotonic())

    engine.set_notification_callback(notify)
    run_check(engine)

    chat_1 = sent[1]
    assert len(chat_1) == 3
    assert all(b - a >= 0.09 for a, b in zip(chat_1, chat_1[1:]))
    assert len(sent[2]) == 1


def test_failed_check_still_sends_pending_notifications(db, fake_fetcher):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    fire(db, alert)
    engine = AlertEngine(db, fake_fetcher())

    async def broken_fetch(symbols):
        raise RuntimeError("price APIs down")

    engine._fetch_prices_batch = broken_fetch
    db.add_alert(1, 1, "TSLA", AlertType.ABOVE, 1.0)  # gives the check a symbol
    sent = []

    async def notify(alert, price):
        sent.append(alert.id)

    engine.set_notification_callback(notify)
    run_check(engine)
    assert sent == [alert.id]


def test_stock_prices_are_fetched_concurrently_with_a_timeout(db, fake_fetcher, monkeypatch):
    import time

    from bot import alerts as alerts_module

    monkeypatch.setattr(alerts_module, "FETCH_TIMEOUT_SECONDS", 0.3)
    fetcher = fake_fetcher({s: 10.0 for s in ("AAPL", "MSFT", "NVDA", "AMZN")})
    original = fetcher.fetch_price

    def slow_fetch(symbol):
        time.sleep(1.0 if symbol == "HANG" else 0.2)
        return original(symbol)

    fetcher.fetch_price = slow_fetch
    engine = AlertEngine(db, fetcher)

    async def timed():
        # Timed inside the loop: asyncio.run waits for the hung thread on exit.
        started = time.monotonic()
        results = await engine._fetch_prices_batch(["AAPL", "MSFT", "NVDA", "AMZN", "HANG"])
        return results, time.monotonic() - started

    results, elapsed = asyncio.run(timed())

    assert elapsed < 0.8  # one at a time would take 1.8 s
    assert all(results[s].price == 10.0 for s in ("AAPL", "MSFT", "NVDA", "AMZN"))
    assert results["HANG"].price is None
    assert "No answer in 0.3s" in results["HANG"].error


def test_scheduler_runs_late_checks_instead_of_dropping_them(db, fake_fetcher):
    engine = AlertEngine(db, fake_fetcher())

    async def start_and_stop():
        await engine.start()
        job = engine.scheduler.get_job("alert_checker")
        await engine.stop()
        return job

    job = asyncio.run(start_and_stop())
    assert job.misfire_grace_time is None
    assert job.coalesce is True
