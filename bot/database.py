from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional
import sqlite3
import json
import logging

from config import config

logger = logging.getLogger(__name__)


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

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        conn = self._get_connection()
        cursor = conn.cursor()

        cursor.execute("""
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
        columns = {row["name"] for row in cursor.execute("PRAGMA table_info(alerts)")}
        for column in (
            "repeat INTEGER DEFAULT 0",
            "armed INTEGER DEFAULT 1",
            "pending_price REAL",
        ):
            if column.split()[0] not in columns:
                cursor.execute(f"ALTER TABLE alerts ADD COLUMN {column}")

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_alerts_user_id ON alerts(user_id)
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_alerts_active ON alerts(is_active)
        """)

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_alerts_symbol ON alerts(symbol)
        """)

        conn.commit()
        conn.close()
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
        conn = self._get_connection()
        cursor = conn.cursor()

        now = datetime.utcnow()

        cursor.execute(
            """
            INSERT INTO alerts
                (user_id, chat_id, symbol, alert_type, target_price, created_at, repeat)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
            (
                user_id,
                chat_id,
                symbol.upper(),
                alert_type.value,
                target_price,
                now.isoformat(),
                int(repeat),
            ),
        )

        alert_id = cursor.lastrowid
        conn.commit()
        conn.close()

        logger.info(
            f"Added alert {alert_id}: {symbol} {alert_type.value} {target_price}"
        )

        return Alert(
            id=alert_id,
            user_id=user_id,
            chat_id=chat_id,
            symbol=symbol.upper(),
            alert_type=alert_type,
            target_price=target_price,
            created_at=now,
            repeat=repeat,
        )

    def get_alert(self, alert_id: int) -> Optional[Alert]:
        conn = self._get_connection()
        cursor = conn.cursor()

        cursor.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,))
        row = cursor.fetchone()
        conn.close()

        return self._row_to_alert(row) if row else None

    def get_user_alerts(self, user_id: int, active_only: bool = True) -> list[Alert]:
        conn = self._get_connection()
        cursor = conn.cursor()

        if active_only:
            cursor.execute(
                """
                SELECT * FROM alerts 
                WHERE user_id = ? AND is_active = 1 
                ORDER BY created_at DESC
            """,
                (user_id,),
            )
        else:
            cursor.execute(
                """
                SELECT * FROM alerts 
                WHERE user_id = ? 
                ORDER BY created_at DESC
            """,
                (user_id,),
            )

        rows = cursor.fetchall()
        conn.close()

        return [self._row_to_alert(row) for row in rows]

    def get_all_active_alerts(self) -> list[Alert]:
        conn = self._get_connection()
        cursor = conn.cursor()

        cursor.execute("SELECT * FROM alerts WHERE is_active = 1")
        rows = cursor.fetchall()
        conn.close()

        return [self._row_to_alert(row) for row in rows]

    def get_alerts_by_symbol(self, symbol: str) -> list[Alert]:
        conn = self._get_connection()
        cursor = conn.cursor()

        cursor.execute(
            """
            SELECT * FROM alerts 
            WHERE symbol = ? AND is_active = 1
        """,
            (symbol.upper(),),
        )

        rows = cursor.fetchall()
        conn.close()

        return [self._row_to_alert(row) for row in rows]

    def deactivate_alert(self, alert_id: int, price: Optional[float] = None) -> bool:
        """Mark an alert as fired. Pass the price to keep its notification
        pending until clear_pending_notification is called."""
        affected = self._update(
            """
            UPDATE alerts
            SET is_active = 0, triggered_at = ?, pending_price = ?
            WHERE id = ?
        """,
            (datetime.utcnow().isoformat(), price, alert_id),
        )
        if affected:
            logger.info(f"Deactivated alert {alert_id}")
        return affected

    def disarm_alert(self, alert_id: int, price: Optional[float] = None) -> bool:
        """Record that a repeating alert fired and wait for it to re-arm."""
        return self._update(
            "UPDATE alerts SET armed = 0, triggered_at = ?, pending_price = ? WHERE id = ?",
            (datetime.utcnow().isoformat(), price, alert_id),
        )

    def get_pending_notifications(self) -> list[Alert]:
        """Fired alerts whose Telegram message has not been sent yet."""
        conn = self._get_connection()
        rows = conn.execute(
            "SELECT * FROM alerts WHERE pending_price IS NOT NULL ORDER BY id"
        ).fetchall()
        conn.close()
        return [self._row_to_alert(row) for row in rows]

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

    def _update(self, sql: str, params: tuple) -> bool:
        conn = self._get_connection()
        affected = conn.execute(sql, params).rowcount
        conn.commit()
        conn.close()
        return affected > 0

    def delete_alert(self, alert_id: int, user_id: int) -> bool:
        conn = self._get_connection()
        cursor = conn.cursor()

        cursor.execute(
            """
            DELETE FROM alerts WHERE id = ? AND user_id = ?
        """,
            (alert_id, user_id),
        )

        affected = cursor.rowcount
        conn.commit()
        conn.close()

        if affected > 0:
            logger.info(f"Deleted alert {alert_id}")

        return affected > 0

    def delete_all_user_alerts(self, user_id: int) -> int:
        conn = self._get_connection()
        cursor = conn.cursor()

        cursor.execute("DELETE FROM alerts WHERE user_id = ?", (user_id,))
        affected = cursor.rowcount
        conn.commit()
        conn.close()

        logger.info(f"Deleted {affected} alerts for user {user_id}")
        return affected

    def get_unique_symbols(self) -> list[str]:
        conn = self._get_connection()
        cursor = conn.cursor()

        cursor.execute("""
            SELECT DISTINCT symbol FROM alerts WHERE is_active = 1
        """)

        symbols = [row["symbol"] for row in cursor.fetchall()]
        conn.close()

        return symbols

    def get_stats(self) -> dict:
        conn = self._get_connection()
        cursor = conn.cursor()

        cursor.execute("SELECT COUNT(*) as total FROM alerts")
        total = cursor.fetchone()["total"]

        cursor.execute("SELECT COUNT(*) as active FROM alerts WHERE is_active = 1")
        active = cursor.fetchone()["active"]

        cursor.execute("SELECT COUNT(DISTINCT user_id) as users FROM alerts")
        users = cursor.fetchone()["users"]

        cursor.execute(
            "SELECT COUNT(DISTINCT symbol) as symbols FROM alerts WHERE is_active = 1"
        )
        symbols = cursor.fetchone()["symbols"]

        conn.close()

        return {
            "total_alerts": total,
            "active_alerts": active,
            "unique_users": users,
            "unique_symbols": symbols,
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
