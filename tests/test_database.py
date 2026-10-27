from bot.database import AlertType


def test_add_and_get(db):
    alert = db.add_alert(1, 10, "aapl", AlertType.ABOVE, 150.0)

    stored = db.get_alert(alert.id)
    assert stored.symbol == "AAPL"
    assert stored.chat_id == 10
    assert stored.alert_type == AlertType.ABOVE
    assert stored.target_price == 150.0
    assert stored.is_active
    assert db.get_alert(999) is None


def test_user_alerts_are_isolated(db):
    db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 150.0)
    db.add_alert(2, 2, "TSLA", AlertType.BELOW, 200.0)

    assert [a.symbol for a in db.get_user_alerts(1)] == ["AAPL"]
    assert [a.symbol for a in db.get_user_alerts(2)] == ["TSLA"]


def test_deactivate(db):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 150.0)

    assert db.deactivate_alert(alert.id)
    assert db.get_user_alerts(1) == []
    inactive = db.get_user_alerts(1, active_only=False)[0]
    assert not inactive.is_active
    assert inactive.triggered_at is not None
    assert db.get_all_active_alerts() == []


def test_delete_requires_owner(db):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 150.0)

    assert not db.delete_alert(alert.id, user_id=2)
    assert db.delete_alert(alert.id, user_id=1)
    assert db.get_alert(alert.id) is None


def test_delete_all_user_alerts(db):
    db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 150.0)
    db.add_alert(1, 1, "TSLA", AlertType.BELOW, 200.0)
    db.add_alert(2, 2, "NVDA", AlertType.ABOVE, 100.0)

    assert db.delete_all_user_alerts(1) == 2
    assert len(db.get_all_active_alerts()) == 1


def test_symbols_and_stats(db):
    db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 150.0)
    db.add_alert(1, 1, "AAPL", AlertType.BELOW, 120.0)
    triggered = db.add_alert(2, 2, "$BTC", AlertType.ABOVE, 1.0)
    db.deactivate_alert(triggered.id)

    assert db.get_unique_symbols() == ["AAPL"]
    assert len(db.get_alerts_by_symbol("aapl")) == 2
    assert db.get_stats() == {
        "total_alerts": 3,
        "active_alerts": 2,
        "unique_users": 2,
        "unique_symbols": 1,
    }


def test_repeat_and_arm_state(db):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 150.0, repeat=True)
    assert alert.repeat and alert.armed

    assert db.disarm_alert(alert.id)
    stored = db.get_alert(alert.id)
    assert stored.is_active and not stored.armed
    assert stored.triggered_at is not None

    assert db.arm_alert(alert.id)
    assert db.get_alert(alert.id).armed


def test_rearm_reactivates_disarmed(db):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 150.0)
    db.deactivate_alert(alert.id)

    assert db.rearm_alert(alert.id)
    stored = db.get_alert(alert.id)
    assert stored.is_active and not stored.armed and not stored.repeat


def test_migrates_old_database(tmp_path):
    import sqlite3

    from bot.database import Database

    path = str(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            symbol TEXT NOT NULL,
            alert_type TEXT NOT NULL,
            target_price REAL NOT NULL,
            created_at TEXT NOT NULL,
            is_active INTEGER DEFAULT 1,
            triggered_at TEXT
        )
    """)
    conn.execute(
        "INSERT INTO alerts (user_id, chat_id, symbol, alert_type, target_price, created_at)"
        " VALUES (1, 1, 'AAPL', 'above', 150, '2026-01-01T00:00:00')"
    )
    conn.commit()
    conn.close()

    db = Database(path)
    old = db.get_user_alerts(1)[0]
    assert not old.repeat and old.armed
    assert db.add_alert(1, 1, "TSLA", AlertType.BELOW, 200.0, repeat=True).repeat
