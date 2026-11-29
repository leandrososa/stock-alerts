from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from contextlib import contextmanager
import sqlite3
import logging

from config import config

logger = logging.getLogger(__name__)

# How long a connection waits for another one (the bot or bot.cli) to finish
# writing before it fails with "database is locked".
BUSY_TIMEOUT_SECONDS = 10


def utcnow() -> datetime:
    """Current UTC time without tzinfo, the format stored in the database."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AlertLimitError(Exception):
    """The user would go over the number of active alerts allowed."""


def limit_message(limit: int, active: int) -> str:
    return (
        f"You can have at most {limit} active alerts and you have {active}. "
        "Remove some with /remove or /clear first."
    )


class AlertType(Enum):
    ABOVE = "above"
    BELOW = "below"

    def is_met(self, target: float, price: float) -> bool:
        if self == AlertType.ABOVE:
            return price >= target
        return price <= target


@dataclass
class Alert:
    id: Optional[int]
    user_id: int
    chat_id: int
    symbol: str
    alert_type: AlertType
    target_price: float
    created_at: datetime
    is_active: bool = True
    triggered_at: Optional[datetime] = None
    # Repeating alerts stay active after they fire. They are disarmed until the
    # price moves back past the target, then they can fire again.
    repeat: bool = False
    armed: bool = True
    # Price at which the alert fired, kept until the Telegram message is sent.
    # Lets the bot send it after a restart or a failed send.
    pending_price: Optional[float] = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "chat_id": self.chat_id,
            "symbol": self.symbol,
            "alert_type": self.alert_type.value,
            "target_price": self.target_price,
            "created_at": self.created_at.isoformat(),
            "is_active": self.is_active,
            "triggered_at": self.triggered_at.isoformat()
            if self.triggered_at
            else None,
            "repeat": self.repeat,
            "armed": self.armed,
            "pending_price": self.pending_price,
        }


class Database:
    def __init__(self, db_path: str = None):
        self.db_path = db_path or config.DATABASE_PATH
        self._init_db()

    @contextmanager
    def _connect(self):
        """A connection that commits on success, rolls back on error and is
        always closed."""
        conn = sqlite3.connect(self.db_path, timeout=BUSY_TIMEOUT_SECONDS)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self):
        with self._connect() as conn:
            # WAL lets the alert checker read while /add or bot.cli writes.
            # The mode is stored in the database file, so setting it once
            # here is enough.
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    alert_type TEXT NOT NULL,
                    target_price REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    is_active INTEGER DEFAULT 1,
                    triggered_at TEXT,
                    repeat INTEGER DEFAULT 0,
                    armed INTEGER DEFAULT 1,
                    pending_price REAL
                )
            """)

            # Databases created by older versions lack these columns.
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(alerts)")}
            for column in (
                "repeat INTEGER DEFAULT 0",
                "armed INTEGER DEFAULT 1",
                "pending_price REAL",
            ):
                if column.split()[0] not in columns:
                    conn.execute(f"ALTER TABLE alerts ADD COLUMN {column}")

            conn.execute("CREATE INDEX IF NOT EXISTS idx_alerts_user_id ON alerts(user_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_alerts_active ON alerts(is_active)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_alerts_symbol ON alerts(symbol)")
        logger.info(f"Database initialized at {self.db_path}")

    def add_alert(
        self,
        user_id: int,
        chat_id: int,
        symbol: str,
        alert_type: AlertType,
        target_price: float,
        repeat: bool = False,
    ) -> Alert:
        return self.add_alerts(
            user_id, chat_id, symbol, [(alert_type, target_price)], repeat
        )[0]

    def add_alerts(
        self,
        user_id: int,
        chat_id: int,
        symbol: str,
        targets: list[tuple[AlertType, float]],
        repeat: bool = False,
        max_active: int = 0,
    ) -> list[Alert]:
        """Store several alerts for one symbol in a single transaction.

        With `max_active` above 0, raises AlertLimitError instead of storing
        anything if the user would end up with more active alerts. The count
        and the inserts share the transaction, so a concurrent /add can't
        slip past the limit.
        """
        now = utcnow()
        symbol = symbol.upper()
        with self._connect() as conn:
            # Take the write lock before counting.
            conn.execute("BEGIN IMMEDIATE")
            if max_active > 0:
                active = conn.execute(
                    "SELECT COUNT(*) FROM alerts WHERE user_id = ? AND is_active = 1",
                    (user_id,),
                ).fetchone()[0]
                if active + len(targets) > max_active:
                    raise AlertLimitError(limit_message(max_active, active))

            alerts = []
            for alert_type, target_price in targets:
                cursor = conn.execute(
                    """
                    INSERT INTO alerts
                        (user_id, chat_id, symbol, alert_type, target_price, created_at, repeat)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                    (
                        user_id,
                        chat_id,
                        symbol,
                        alert_type.value,
                        target_price,
                        now.isoformat(),
                        int(repeat),
                    ),
                )
                alerts.append(
                    Alert(
                        id=cursor.lastrowid,
                        user_id=user_id,
                        chat_id=chat_id,
                        symbol=symbol,
                        alert_type=alert_type,
                        target_price=target_price,
                        created_at=now,
                        repeat=repeat,
                    )
                )

        for alert in alerts:
            logger.info(
                f"Added alert {alert.id}: {symbol} {alert.alert_type.value} {alert.target_price}"
            )
        return alerts

    def _select(self, sql: str, params: tuple = ()) -> list[Alert]:
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_alert(row) for row in rows]

    def get_alert(self, alert_id: int) -> Optional[Alert]:
        alerts = self._select("SELECT * FROM alerts WHERE id = ?", (alert_id,))
        return alerts[0] if alerts else None

    def get_user_alerts(self, user_id: int, active_only: bool = True) -> list[Alert]:
        if active_only:
            return self._select(
                "SELECT * FROM alerts WHERE user_id = ? AND is_active = 1 "
                "ORDER BY created_at DESC, id DESC",
                (user_id,),
            )
        return self._select(
            "SELECT * FROM alerts WHERE user_id = ? ORDER BY created_at DESC, id DESC",
            (user_id,),
        )

    def count_active_alerts(self, user_id: int) -> int:
        with self._connect() as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM alerts WHERE user_id = ? AND is_active = 1",
                (user_id,),
            ).fetchone()[0]

    def get_all_active_alerts(self) -> list[Alert]:
        return self._select("SELECT * FROM alerts WHERE is_active = 1")

    def get_alerts_by_symbol(self, symbol: str) -> list[Alert]:
        return self._select(
            "SELECT * FROM alerts WHERE symbol = ? AND is_active = 1",
            (symbol.upper(),),
        )

    def deactivate_alert(self, alert_id: int, price: Optional[float] = None) -> bool:
        """Mark an alert as fired. Pass the price to keep its notification
        pending until clear_pending_notification is called."""
        affected = self._update(
            """
            UPDATE alerts
            SET is_active = 0, triggered_at = ?, pending_price = ?
            WHERE id = ?
        """,
            (utcnow().isoformat(), price, alert_id),
        )
        if affected:
            logger.info(f"Deactivated alert {alert_id}")
        return affected

    def disarm_alert(self, alert_id: int, price: Optional[float] = None) -> bool:
        """Record that a repeating alert fired and wait for it to re-arm."""
        return self._update(
            "UPDATE alerts SET armed = 0, triggered_at = ?, pending_price = ? WHERE id = ?",
            (utcnow().isoformat(), price, alert_id),
        )

    def get_pending_notifications(self) -> list[Alert]:
        """Fired alerts whose Telegram message has not been sent yet."""
        return self._select(
            "SELECT * FROM alerts WHERE pending_price IS NOT NULL ORDER BY id"
        )

    def clear_pending_notification(self, alert_id: int) -> bool:
        return self._update(
            "UPDATE alerts SET pending_price = NULL WHERE id = ?", (alert_id,)
        )

    def arm_alert(self, alert_id: int) -> bool:
        return self._update("UPDATE alerts SET armed = 1 WHERE id = ?", (alert_id,))

    def rearm_alert(self, alert_id: int) -> bool:
        """Reactivate a fired alert. It fires again after the price crosses back."""
        return self._update(
            "UPDATE alerts SET is_active = 1, armed = 0 WHERE id = ?", (alert_id,)
        )

    def _execute(self, sql: str, params: tuple) -> int:
        """Run a write statement and return the number of rows it changed."""
        with self._connect() as conn:
            return conn.execute(sql, params).rowcount

    def _update(self, sql: str, params: tuple) -> bool:
        return self._execute(sql, params) > 0

    def delete_alert(self, alert_id: int, user_id: int) -> bool:
        deleted = self._update(
            "DELETE FROM alerts WHERE id = ? AND user_id = ?", (alert_id, user_id)
        )
        if deleted:
            logger.info(f"Deleted alert {alert_id}")
        return deleted

    def delete_all_user_alerts(self, user_id: int) -> int:
        """Delete the user's active alerts, the ones /clear lists and counts.

        Fired alerts stay, so their notifications can still be sent and the
        Re-arm button on them keeps working.
        """
        affected = self._execute(
            "DELETE FROM alerts WHERE user_id = ? AND is_active = 1", (user_id,)
        )
        logger.info(f"Deleted {affected} alerts for user {user_id}")
        return affected

    def deactivate_chat_alerts(self, chat_id: int) -> int:
        """Stop every active alert that notifies this chat."""
        affected = self._execute(
            "UPDATE alerts SET is_active = 0 WHERE chat_id = ? AND is_active = 1",
            (chat_id,),
        )
        if affected:
            logger.info(f"Deactivated {affected} alerts for chat {chat_id}")
        return affected

    def get_unique_symbols(self) -> list[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT symbol FROM alerts WHERE is_active = 1"
            ).fetchall()
        return [row["symbol"] for row in rows]

    def get_stats(self, user_id: Optional[int] = None) -> dict:
        """Counts over every alert, or over one user's alerts."""
        where, params = ("WHERE user_id = ?", (user_id,)) if user_id is not None else ("", ())
        with self._connect() as conn:
            row = conn.execute(f"""
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(is_active = 1), 0) AS active,
                    COUNT(DISTINCT user_id) AS users,
                    COUNT(DISTINCT CASE WHEN is_active = 1 THEN symbol END) AS symbols
                FROM alerts {where}
            """, params).fetchone()

        return {
            "total_alerts": row["total"],
            "active_alerts": row["active"],
            "unique_users": row["users"],
            "unique_symbols": row["symbols"],
        }

    def _row_to_alert(self, row: sqlite3.Row) -> Alert:
        return Alert(
            id=row["id"],
            user_id=row["user_id"],
            chat_id=row["chat_id"],
            symbol=row["symbol"],
            alert_type=AlertType(row["alert_type"]),
            target_price=row["target_price"],
            created_at=datetime.fromisoformat(row["created_at"]),
            is_active=bool(row["is_active"]),
            triggered_at=datetime.fromisoformat(row["triggered_at"])
            if row["triggered_at"]
            else None,
            repeat=bool(row["repeat"]),
            armed=bool(row["armed"]),
            pending_price=row["pending_price"],
        )
