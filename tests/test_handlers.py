"""Telegram handlers, driven with minimal stand-ins for the Telegram objects."""

import asyncio
import sqlite3
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from telegram.error import Forbidden, NetworkError
from telegram.ext import ApplicationHandlerStop

from bot import handlers
from bot.alerts import AlertEngine
from bot.database import AlertType


class FakeMessage:
    def __init__(self):
        self.replies: list[str] = []
        self.chat = SimpleNamespace(send_action=self._noop)

    async def _noop(self, *args, **kwargs):
        pass

    async def reply_text(self, text, **kwargs):
        self.replies.append(text)


class FakeQuery:
    def __init__(self, data):
        self.data = data
        self.message = FakeMessage()
        self.answers: list[str | None] = []
        self.markup_removed = False

    async def answer(self, text=None, **kwargs):
        self.answers.append(text)

    async def edit_message_reply_markup(self, reply_markup=None):
        self.markup_removed = reply_markup is None

    async def edit_message_text(self, text, **kwargs):
        self.message.replies.append(text)


def make_update(user_id=1, message=None, query=None):
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        effective_chat=SimpleNamespace(id=user_id),
        message=message,
        callback_query=query,
    )


@pytest.fixture
def setup(db, fake_fetcher, monkeypatch):
    fetcher = fake_fetcher({"GGAL": 40.0, "AAPL": 110.0})
    monkeypatch.setattr(handlers, "db", db)
    monkeypatch.setattr(handlers, "engine", AlertEngine(db, fetcher))
    return fetcher


def run_command(handler, *args, user_id=1):
    message = FakeMessage()
    context = SimpleNamespace(args=list(args))
    asyncio.run(handler(make_update(user_id, message=message), context))
    return message.replies


def press(data, user_id=1):
    query = FakeQuery(data)
    asyncio.run(handlers.on_button(make_update(user_id, query=query), None))
    return query


def test_add_several_alerts(setup, db):
    replies = run_command(
        handlers.cmd_add, "ggal", "below", "33.5", "43.3", "above", "79.4"
    )

    assert "3 Alerts Created" in replies[-1]
    assert [(a.alert_type, a.target_price) for a in reversed(db.get_user_alerts(1))] == [
        (AlertType.BELOW, 33.5),
        (AlertType.BELOW, 43.3),
        (AlertType.ABOVE, 79.4),
    ]
    # 43.3 is above the current price of 40, so that alert is already met
    assert replies[-1].count("already met") == 1


def test_add_repeat(setup, db):
    replies = run_command(handlers.cmd_add, "AAPL", "above", "120", "repeat")
    assert "Repeating" in replies[-1]
    assert db.get_user_alerts(1)[0].repeat


def test_add_reports_parse_errors(setup, db):
    replies = run_command(handlers.cmd_add, "AAPL", "above", "120", "below")
    assert "'below' needs at least one price" in replies[-1]
    assert db.get_user_alerts(1) == []


def test_notification_keyboard(db):
    one_shot = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    repeating = db.add_alert(1, 1, "AAPL", AlertType.BELOW, 100.0, repeat=True)

    def callbacks(alert):
        keyboard = handlers.notification_keyboard(alert).inline_keyboard
        return [button.callback_data for row in keyboard for button in row]

    assert callbacks(one_shot) == [f"rearm_{one_shot.id}", f"step_{one_shot.id}", f"price_{one_shot.id}"]
    assert callbacks(repeating)[0] == f"delete_{repeating.id}"


def test_rearm_button(setup, db):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    db.deactivate_alert(alert.id)

    query = press(f"rearm_{alert.id}")
    assert "re-armed" in query.message.replies[-1]
    assert query.markup_removed
    stored = db.get_alert(alert.id)
    assert stored.is_active and not stored.armed

    assert press(f"rearm_{alert.id}").answers == ["This alert is already active."]


def test_step_button_creates_next_alert(setup, db):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    db.deactivate_alert(alert.id)

    query = press(f"step_{alert.id}")
    new = db.get_user_alerts(1)[0]
    # price is 110, past the 100 target, so +5% is taken from 110
    assert (new.alert_type, new.target_price) == (AlertType.ABOVE, 115.5)
    assert f"#{new.id}" in query.message.replies[-1]


def test_price_button(setup, db):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    query = press(f"price_{alert.id}")
    assert "$110.00" in query.message.replies[-1]


def test_delete_button(setup, db):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0, repeat=True)
    press(f"delete_{alert.id}")
    assert db.get_alert(alert.id) is None


def test_buttons_check_owner(setup, db):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    query = press(f"delete_{alert.id}", user_id=2)
    assert query.answers == ["This is not your alert."]
    assert db.get_alert(alert.id) is not None


def test_clear_buttons(setup, db):
    db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)

    assert press("clear_confirm_1", user_id=2).answers == ["These are not your alerts."]
    assert len(db.get_user_alerts(1)) == 1

    query = press("clear_confirm_1")
    assert query.message.replies == ["✅ Deleted 1 alerts."]
    assert db.get_user_alerts(1) == []


def test_price_shows_usd_for_argentine_stocks(db, fake_fetcher, monkeypatch):
    fetcher = fake_fetcher({"GGAL.BA": 6250.0, "USD.MEP": 1562.5}, currency="ARS")
    monkeypatch.setattr(handlers, "engine", AlertEngine(db, fetcher))

    replies = run_command(handlers.cmd_price, "GGAL.BA")
    assert "US$ 4.00" in replies[-1]


def test_dolar_command(db, fake_fetcher, monkeypatch):
    fetcher = fake_fetcher()
    fetcher.fetch_dollar_rates = lambda: {"bolsa": 1563.9, "blue": 1565.0}
    monkeypatch.setattr(handlers, "engine", AlertEngine(db, fetcher))

    reply = run_command(handlers.cmd_dolar)[-1]
    assert "Dólar MEP: $1,563.90 ARS" in reply
    assert "Dólar Blue" in reply
    assert "CCL" not in reply


class FakeBot:
    def __init__(self, error=None):
        self.error = error
        self.sent: list[dict] = []

    async def send_message(self, **kwargs):
        if self.error:
            raise self.error
        self.sent.append(kwargs)


def fired_alert(db, minutes_ago):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    db.deactivate_alert(alert.id, 101.0)
    conn = sqlite3.connect(db.db_path)
    conn.execute(
        "UPDATE alerts SET triggered_at = ? WHERE id = ?",
        ((datetime.utcnow() - timedelta(minutes=minutes_ago)).isoformat(), alert.id),
    )
    conn.commit()
    conn.close()
    return db.get_alert(alert.id)


def test_notification_text(db, monkeypatch):
    fake_bot = FakeBot()
    monkeypatch.setattr(handlers, "bot", fake_bot)

    asyncio.run(handlers.send_alert_notification(fired_alert(db, 0), 101.0))
    asyncio.run(handlers.send_alert_notification(fired_alert(db, 75), 101.0))

    on_time, late = (message["text"] for message in fake_bot.sent)
    assert "Current: $101.00" in on_time
    assert "delayed" not in on_time
    assert "Price: $101.00 (1 h 15 min ago, message delayed)" in late


def test_notification_errors(db, monkeypatch):
    alert = fired_alert(db, 0)

    # Blocked by the user: logged, not retried
    monkeypatch.setattr(handlers, "bot", FakeBot(Forbidden("bot was blocked")))
    asyncio.run(handlers.send_alert_notification(alert, 101.0))

    # Network error: raised so the alert engine retries
    monkeypatch.setattr(handlers, "bot", FakeBot(NetworkError("timed out")))
    with pytest.raises(NetworkError):
        asyncio.run(handlers.send_alert_notification(alert, 101.0))


MARKDOWN_V2_RESERVED = set("_*[]()~`>#+-=|{}.!")


def unescaped_markdown_v2(text: str) -> list[str]:
    """Reserved characters Telegram would reject, other than *bold* markers."""
    problems = []
    escaped = False
    for char in text:
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char in MARKDOWN_V2_RESERVED and char != "*":
            problems.append(char)
    return problems


@pytest.mark.parametrize("text", [handlers.WELCOME_TEXT, handlers.HELP_TEXT])
def test_markdown_v2_texts_are_escaped(text):
    # An unescaped '+' in /help made Telegram reject it (issue #1)
    assert unescaped_markdown_v2(text) == []
    assert text.replace("\\*", "").count("*") % 2 == 0


def guarded(user_id, *, query=None):
    message = None if query else FakeMessage()
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        effective_message=message,
        callback_query=query,
    )
    asyncio.run(handlers.guard_access(update, None))
    return message


def test_guard_lets_everyone_in_without_allowlist(monkeypatch):
    monkeypatch.setattr(handlers.config, "ALLOWED_USER_IDS", frozenset())
    assert guarded(99).replies == []


def test_guard_stops_users_outside_allowlist(monkeypatch):
    monkeypatch.setattr(handlers.config, "ALLOWED_USER_IDS", frozenset({1}))
    assert guarded(1).replies == []

    message = FakeMessage()
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=99), effective_message=message, callback_query=None
    )
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(handlers.guard_access(update, None))
    assert message.replies == ["🔒 This bot is private. Your Telegram user ID is 99."]

    query = FakeQuery("delete_1")
    with pytest.raises(ApplicationHandlerStop):
        guarded(99, query=query)
    assert query.answers == ["🔒 This bot is private. Your Telegram user ID is 99."]


def test_add_reports_alert_limit(setup, db, monkeypatch):
    monkeypatch.setattr(handlers.config, "MAX_ALERTS_PER_USER", 2)
    replies = run_command(handlers.cmd_add, "AAPL", "above", "120", "130", "140")
    assert "at most 2 active alerts" in replies[-1]
    assert db.get_user_alerts(1) == []


def test_step_and_rearm_buttons_respect_alert_limit(setup, db, monkeypatch):
    monkeypatch.setattr(handlers.config, "MAX_ALERTS_PER_USER", 1)
    db.add_alert(1, 1, "AAPL", AlertType.BELOW, 90.0)
    fired = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    db.deactivate_alert(fired.id)

    assert "at most 1 active alerts" in press(f"step_{fired.id}").message.replies[-1]
    assert "at most 1 active alerts" in press(f"rearm_{fired.id}").message.replies[-1]
    assert len(db.get_user_alerts(1)) == 1
    assert not db.get_alert(fired.id).is_active


class FailingMessage(FakeMessage):
    async def reply_text(self, text, **kwargs):
        raise Forbidden("Forbidden: bot was blocked by the user")


class FailingQuery(FakeQuery):
    async def answer(self, text=None, **kwargs):
        raise NetworkError("Query is too old")


def test_guard_stops_users_even_when_the_reply_fails(monkeypatch):
    monkeypatch.setattr(handlers.config, "ALLOWED_USER_IDS", frozenset({1}))
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=99),
        effective_message=FailingMessage(),
        callback_query=None,
    )
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(handlers.guard_access(update, None))

    with pytest.raises(ApplicationHandlerStop):
        guarded(99, query=FailingQuery("delete_1"))


def test_guard_blocks_later_handler_groups_when_the_reply_fails(monkeypatch):
    # Through PTB's real dispatch loop: any exception from group -1 other than
    # ApplicationHandlerStop goes to the error handler and group 0 still runs.
    from telegram.ext import Application, TypeHandler

    monkeypatch.setattr(handlers.config, "ALLOWED_USER_IDS", frozenset({1}))
    reached = []

    async def command(update, context):
        reached.append(update)

    app = Application.builder().token("123:test").build()
    app.add_handler(TypeHandler(SimpleNamespace, handlers.guard_access), group=-1)
    app.add_handler(TypeHandler(SimpleNamespace, command))
    app.add_error_handler(handlers.on_error)
    app._initialized = True  # initialize() would call Telegram's getMe

    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=99),
        effective_message=FailingMessage(),
        callback_query=None,
    )
    asyncio.run(app.process_update(update))
    assert reached == []
