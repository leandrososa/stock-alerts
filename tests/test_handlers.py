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
from bot.database import AlertType, utcnow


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
        ((utcnow() - timedelta(minutes=minutes_ago)).isoformat(), alert.id),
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


PRIVATE_CHAT = SimpleNamespace(id=99, type="private")


def guarded(user_id, *, query=None):
    message = None if query else FakeMessage()
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        effective_chat=PRIVATE_CHAT,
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
        effective_user=SimpleNamespace(id=99),
        effective_chat=PRIVATE_CHAT,
        effective_message=message,
        callback_query=None,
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
        effective_chat=PRIVATE_CHAT,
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
        effective_chat=PRIVATE_CHAT,
        effective_message=FailingMessage(),
        callback_query=None,
    )
    asyncio.run(app.process_update(update))
    assert reached == []


TELEGRAM_HTML_TAGS = {"b", "i", "code"}


def telegram_html_errors(text):
    """Problems Telegram's HTML parser would reject: unknown or unclosed
    tags, which is what an unescaped '<' in a symbol turns into."""
    from html.parser import HTMLParser

    errors, stack = [], []

    class Checker(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag not in TELEGRAM_HTML_TAGS:
                errors.append(f"<{tag}>")
            stack.append(tag)

        def handle_endtag(self, tag):
            if not stack or stack.pop() != tag:
                errors.append(f"</{tag}>")

    Checker(convert_charrefs=True).feed(text)
    return errors + [f"unclosed <{tag}>" for tag in stack]


class RecordingMessage(FakeMessage):
    def __init__(self):
        super().__init__()
        self.parse_modes = []

    async def reply_text(self, text, **kwargs):
        self.replies.append(text)
        self.parse_modes.append(kwargs.get("parse_mode"))


def run_recorded(handler, *args, user_id=1):
    message = RecordingMessage()
    context = SimpleNamespace(args=list(args))
    asyncio.run(handler(make_update(user_id, message=message), context))
    return message


ODD_SYMBOL = "$A_B<C>*`["


def test_symbols_with_markup_characters_are_escaped(db, fake_fetcher, monkeypatch):
    # Legacy Markdown made Telegram reject these messages, and the alert
    # notification was then dropped for good.
    fetcher = fake_fetcher({ODD_SYMBOL: 2.0})
    monkeypatch.setattr(handlers, "db", db)
    monkeypatch.setattr(handlers, "engine", AlertEngine(db, fetcher))

    added = run_recorded(handlers.cmd_add, ODD_SYMBOL, "above", "1", "below", "1.5", "repeat")
    alert = db.get_user_alerts(1)[0]
    db.disarm_alert(alert.id, 2.0)  # shows "(waiting to re-arm)" in the lists
    listed = run_recorded(handlers.cmd_list)
    grouped = run_recorded(handlers.cmd_listgroup)
    priced = run_recorded(handlers.cmd_price, ODD_SYMBOL)

    fake_bot = FakeBot()
    monkeypatch.setattr(handlers, "bot", fake_bot)
    asyncio.run(handlers.send_alert_notification(alert, 2.0))
    notification = fake_bot.sent[0]

    texts = [*added.replies, *listed.replies, *grouped.replies, *priced.replies]
    assert {*added.parse_modes, *listed.parse_modes, *grouped.parse_modes,
            *priced.parse_modes, notification["parse_mode"]} == {"HTML"}
    for text in [*texts, notification["text"]]:
        assert telegram_html_errors(text) == []
        assert "$A_B&lt;C&gt;*`[" in text


def test_long_alert_lists_are_split(db, fake_fetcher, monkeypatch):
    monkeypatch.setattr(handlers, "db", db)
    monkeypatch.setattr(handlers, "engine", AlertEngine(db, fake_fetcher()))
    targets = [(AlertType.ABOVE, 1000.0 + n) for n in range(150)]
    ids = [a.id for a in db.add_alerts(1, 1, "AAPL", targets, repeat=True)]
    db.add_alerts(1, 1, "$BTC", [(AlertType.BELOW, 50000.0)])

    for handler in (handlers.cmd_list, handlers.cmd_listgroup):
        message = run_recorded(handler)
        assert len(message.replies) > 1
        for part in message.replies:
            assert len(part.encode("utf-16-le")) // 2 <= handlers.MESSAGE_LIMIT
            assert telegram_html_errors(part) == []
        text = "\n".join(message.replies)
        assert all(f"#{alert_id} " in text for alert_id in ids)
        assert "$BTC" in text


def test_split_message_keeps_blocks_together():
    assert handlers.split_message(["a" * 6, "b" * 3, "c" * 3], limit=8) == [
        "a" * 6,
        "bbb\nccc",
    ]
    # A block too long for one message is split at its line breaks
    assert handlers.split_message(["x\n" * 4 + "x"], limit=4) == ["x\nx", "x\nx", "x"]


def test_commands_ignore_edited_messages(db, fake_fetcher):
    from datetime import timezone

    from telegram import Chat, Message, MessageEntity, Update
    from telegram.ext import Application, CommandHandler

    app = Application.builder().token("123:test").build()
    handlers.setup_handlers(app, db, AlertEngine(db, fake_fetcher()))
    commands = [h for h in app.handlers[0] if isinstance(h, CommandHandler)]
    assert commands

    message = Message(
        message_id=1,
        date=datetime.now(timezone.utc),
        chat=Chat(id=1, type="private"),
        text="/add AAPL above 150",
        entities=[MessageEntity(MessageEntity.BOT_COMMAND, 0, 4)],
    )
    new = Update(update_id=1, message=message)
    edited = Update(update_id=2, edited_message=message)
    for handler in commands:
        assert handler.filters.check_update(new)
        assert not handler.filters.check_update(edited)


def test_clear_keeps_fired_alerts_and_checks_cancel_owner(setup, db):
    active = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    fired = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 50.0)
    db.deactivate_alert(fired.id, 51.0)

    replies = run_command(handlers.cmd_clear)
    assert replies == ["⚠️ Delete all 1 alerts?"]

    assert press("clear_cancel_1", user_id=2).answers == ["These are not your alerts."]
    assert press("clear_cancel_1").message.replies == ["❌ Cancelled."]
    assert press("clear_cancel").message.replies == ["❌ Cancelled."]  # older buttons
    assert press("clear_confirm_oops").message.replies == []  # no crash

    assert press("clear_confirm_1").message.replies == ["✅ Deleted 1 alerts."]
    assert db.get_alert(active.id) is None
    assert db.get_alert(fired.id) is not None


class OldMessageQuery(FakeQuery):
    async def edit_message_reply_markup(self, reply_markup=None):
        from telegram.error import BadRequest

        raise BadRequest("Message can't be edited")


def test_buttons_confirm_even_when_the_markup_cant_be_removed(setup, db):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    db.deactivate_alert(alert.id, 101.0)

    for data in (f"step_{alert.id}", f"rearm_{alert.id}", f"delete_{alert.id}"):
        query = OldMessageQuery(data)
        asyncio.run(handlers.on_button(make_update(1, query=query), None))
        assert len(query.message.replies) == 1, data
        assert not query.message.replies[0].startswith("❌")


def test_step_button_ignores_a_double_tap(setup, db):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    db.deactivate_alert(alert.id, 101.0)
    fetcher = setup
    original = fetcher.fetch_price_async

    async def slow_price(symbol):
        await asyncio.sleep(0.05)
        return await original(symbol)

    fetcher.fetch_price_async = slow_price

    async def double_tap():
        first, second = FakeQuery(f"step_{alert.id}"), FakeQuery(f"step_{alert.id}")
        await asyncio.gather(
            handlers.on_button(make_update(1, query=first), None),
            handlers.on_button(make_update(1, query=second), None),
        )
        return first, second

    first, second = asyncio.run(double_tap())
    assert second.answers == ["Already creating it..."]
    assert len(db.get_user_alerts(1)) == 1  # one new alert, not two


def test_stats_are_per_user_on_a_public_bot(setup, db, monkeypatch):
    db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 100.0)
    db.add_alert(2, 2, "TSLA", AlertType.ABOVE, 100.0)

    monkeypatch.setattr(handlers.config, "ALLOWED_USER_IDS", frozenset())
    public = run_command(handlers.cmd_stats)[-1]
    assert "Your Statistics" in public
    assert "Active Alerts: 1" in public
    assert "Users" not in public

    monkeypatch.setattr(handlers.config, "ALLOWED_USER_IDS", frozenset({1, 2}))
    private = run_command(handlers.cmd_stats)[-1]
    assert "Bot Statistics" in private
    assert "Active Alerts: 2" in private
    assert "Users: 2" in private


def test_blocked_chat_stops_its_alerts(db, monkeypatch):
    monkeypatch.setattr(handlers, "db", db)
    alert = fired_alert(db, 0)
    repeating = db.add_alert(1, 1, "TSLA", AlertType.ABOVE, 1.0, repeat=True)
    other_chat = db.add_alert(2, 2, "TSLA", AlertType.ABOVE, 1.0)

    monkeypatch.setattr(handlers, "bot", FakeBot(Forbidden("bot was blocked by the user")))
    asyncio.run(handlers.send_alert_notification(alert, 101.0))
    assert not db.get_alert(repeating.id).is_active
    assert db.get_alert(other_chat.id).is_active


def test_guard_stays_quiet_in_groups(monkeypatch):
    monkeypatch.setattr(handlers.config, "ALLOWED_USER_IDS", frozenset({1}))
    message = FakeMessage()
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=99),
        effective_chat=SimpleNamespace(id=-100, type="supergroup"),
        effective_message=message,
        callback_query=None,
    )
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(handlers.guard_access(update, None))
    assert message.replies == []


def test_price_without_a_usable_mep_rate(db, fake_fetcher, monkeypatch):
    fetcher = fake_fetcher({"GGAL.BA": 6250.0, "USD.MEP": 0.0}, currency="ARS")
    monkeypatch.setattr(handlers, "engine", AlertEngine(db, fetcher))
    reply = run_command(handlers.cmd_price, "GGAL.BA")[-1]
    assert "6,250.00" in reply
    assert "US$" not in reply
