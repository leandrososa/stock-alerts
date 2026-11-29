import asyncio
import logging
from html import escape
from datetime import timedelta
from typing import Optional

from telegram import Bot, Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, Forbidden
from telegram.ext import (
    Application,
    ApplicationHandlerStop,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
    TypeHandler,
    filters,
)

from .database import Database, Alert, AlertType, utcnow
from .alerts import AlertEngine
from .service import (
    ADD_USAGE,
    AlertLimitError,
    check_alert_limit,
    parse_alert_spec,
    create_alerts,
    next_step_target,
    storage_symbol,
)
from data.symbols import SymbolValidator, SymbolType, DOLLAR_RATES
from config import config

logger = logging.getLogger(__name__)

db: Optional[Database] = None
engine: Optional[AlertEngine] = None
bot: Optional[Bot] = None

STEP_PERCENT = 5
# Telegram rejects longer messages. Counted in UTF-16 code units, like Telegram.
MESSAGE_LIMIT = 4096
# Notifications sent later than this (after a restart or a failed send) say so.
LATE_NOTIFICATION = timedelta(minutes=1)

# MarkdownV2: every reserved character outside *bold* needs a backslash.
# tests/test_handlers.py checks both texts.
WELCOME_TEXT = r"""
🚀 *Welcome to Price Alert Bot\!*

Track prices for:
• 🇺🇸 US Stocks \(AAPL, TSLA, etc\.\)
• 🇦🇷 Argentina Stocks \(GGAL\.BA, YPFD\.BA\)
• 🪙 Crypto \($BTC, $ETH, $SOL\)
• 💵 Argentine dollar \(USD\.MEP, USD\.BLUE\)

*Quick Start:*
/add AAPL above 150 \- Alert when Apple goes above $150
/add GGAL below 33\.5 30 above 45 \- Three alerts at once
/add $BTC above 50000 repeat \- Alert every time Bitcoin crosses $50k
/dolar \- Today's dollar rates

Type /help for all commands\.
"""

HELP_TEXT = r"""
📚 *Available Commands:*

*Alerts:*
/add \<symbol\> \<above\|below\> \<price\> \[price\.\.\.\] \[repeat\]
   Create one or more price alerts
   Example: /add AAPL above 150
   Several: /add GGAL below 33\.5 30 above 45
   Range: /add AAPL 120 150 \(creates below\+above\)
   Repeat: /add $BTC above 50000 repeat
   Repeating alerts notify you every time the price crosses the target
   Crypto needs the $ prefix: /add $HBAR 0\.06 0\.08
   Without it, LTC or BTC is the US stock with that ticker

/list or /alerts
   Show all your active alerts

/listgroup
   Show your active alerts grouped by asset

/remove \<id\>
   Delete an alert by ID
   Example: /remove 5

/clear
   Delete all your alerts

*Prices:*
/price \<symbol\>
   Get current price
   Example: /price TSLA
   Short: /p $BTC

/dolar
   Argentine dollar rates \(MEP, CCL, blue\.\.\.\)

*Info:*
/stats \- Bot statistics
/help \- This message

*Supported Assets:*
• US Stocks: AAPL, TSLA, NVDA\.\.\.
• Argentina: GGAL\.BA, YPFD\.BA\.\.\.
• Crypto: $BTC, $ETH, $SOL\.\.\.
• Dollar: USD\.MEP, USD\.CCL, USD\.BLUE, USD\.OFICIAL\.\.\.
"""


def setup_handlers(
    application: Application, database: Database, alert_engine: AlertEngine
):
    global db, engine, bot
    db = database
    engine = alert_engine
    bot = application.bot

    # Group -1 runs before every other handler and can stop the update.
    application.add_handler(TypeHandler(Update, guard_access), group=-1)

    commands = [
        (["start"], cmd_start),
        (["help"], cmd_help),
        (["add"], cmd_add),
        (["list", "alerts"], cmd_list),
        (["listgroup"], cmd_listgroup),
        (["remove", "delete"], cmd_remove),
        (["price", "p"], cmd_price),
        (["dolar", "usd"], cmd_dolar),
        (["clear"], cmd_clear),
        (["stats"], cmd_stats),
    ]
    for names, callback in commands:
        # New messages only: editing a sent command must not run it again,
        # and edited updates have no update.message.
        application.add_handler(
            CommandHandler(names, callback, filters=filters.UpdateType.MESSAGE)
        )

    application.add_handler(CallbackQueryHandler(on_button))
    application.add_error_handler(on_error)


async def guard_access(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Stop updates from users outside ALLOWED_USER_IDS, when it is set."""
    allowed = config.ALLOWED_USER_IDS
    if not allowed:
        return
    user = update.effective_user
    if user is not None and user.id in allowed:
        return

    user_id = user.id if user is not None else None
    logger.warning("Ignored an update from user %s, who is not allowed", user_id)
    text = "🔒 This bot is private."
    if user_id is not None:
        text += f" Your Telegram user ID is {user_id}."
    # Stop the update even when the reply fails: an exception other than
    # ApplicationHandlerStop would let it through to the command handlers.
    try:
        chat = update.effective_chat
        if update.callback_query is not None:
            await update.callback_query.answer(text)
        elif (
            update.effective_message is not None
            and chat is not None
            and chat.type == "private"
        ):
            # Only in private chats: in a group the bot would answer every
            # message from every member who isn't allowed.
            await update.effective_message.reply_text(text)
    except Exception:
        logger.warning("Could not tell user %s the bot is private", user_id, exc_info=True)
    raise ApplicationHandlerStop


async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE):
    logger.error("Error while handling an update", exc_info=context.error)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(WELCOME_TEXT, parse_mode="MarkdownV2")


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(HELP_TEXT, parse_mode="MarkdownV2")


async def cmd_add(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) < 3:
        await update.message.reply_text(f"❌ Usage: /add {ADD_USAGE}")
        return

    symbol = context.args[0].upper()
    try:
        spec = parse_alert_spec(context.args[1:])
    except ValueError as e:
        await update.message.reply_text(f"❌ {e}")
        return

    if SymbolValidator.identify(symbol).symbol_type == SymbolType.UNKNOWN:
        await update.message.reply_text(
            f"⚠️ Unknown symbol type: {symbol}\nI'll try to fetch it anyway..."
        )

    loop = asyncio.get_running_loop()
    try:
        created = await loop.run_in_executor(
            None,
            lambda: create_alerts(
                db,
                engine.fetcher,
                symbol,
                spec,
                user_id=update.effective_user.id,
                chat_id=update.effective_chat.id,
                max_active=config.MAX_ALERTS_PER_USER,
            ),
        )
    except AlertLimitError as e:
        await update.message.reply_text(f"❌ {e}")
        return
    except LookupError as e:
        await update.message.reply_text(
            f"❌ {e}\n\nPlease check the symbol and try again."
        )
        return

    result = created.price
    count = len(created.alerts)
    title = "Alert Created" if count == 1 else f"{count} Alerts Created"
    response = f"✅ <b>{title}</b> • {escape(created.display_symbol)}\n"
    for alert in created.alerts:
        response += f"\n#{alert.id} {describe_target(alert, result.currency)}"
        if alert.alert_type.is_met(alert.target_price, result.price):
            response += " ⚠️ <i>already met</i>"

    response += f"\n\n💰 Current: {format_price(result.price, result.currency)}"
    if result.change_24h is not None:
        change_emoji = "🟢" if result.change_24h >= 0 else "🔴"
        response += f" {change_emoji} {result.change_24h:+.2f}%"

    if spec.repeat:
        response += "\n🔁 Repeating: you'll be notified every time the price crosses"

    await update.message.reply_text(response, parse_mode="HTML")


def describe_target(alert: Alert, currency: str) -> str:
    """'📈 above $150.00' plus a 🔁 marker for repeating alerts."""
    arrow = "📈" if alert.alert_type == AlertType.ABOVE else "📉"
    text = f"{arrow} {alert.alert_type.value} {format_price(alert.target_price, currency)}"
    if alert.repeat:
        text += " 🔁"
    if not alert.armed:
        text += " <i>(waiting to re-arm)</i>"
    return text


async def cmd_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    alerts = db.get_user_alerts(user_id, active_only=True)

    if not alerts:
        await update.message.reply_text(
            "📭 You have no active alerts.\nUse /add to create one!"
        )
        return

    blocks = ["📋 <b>Your Active Alerts</b>\n"]

    for alert in alerts:
        symbol_info = SymbolValidator.identify(alert.symbol)
        currency = SymbolValidator.currency(alert.symbol)

        blocks.append(
            f"#{alert.id} • {escape(symbol_info.display_name)}\n"
            f"  {describe_target(alert, currency)}\n"
            f"  📅 {alert.created_at.strftime('%Y-%m-%d %H:%M')}\n"
        )

    blocks.append(LIST_FOOTER)
    await reply_in_parts(update.message, blocks)


async def cmd_listgroup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    alerts = db.get_user_alerts(user_id, active_only=True)

    if not alerts:
        await update.message.reply_text(
            "📭 You have no active alerts.\nUse /add to create one!"
        )
        return

    grouped_alerts: dict[str, list[Alert]] = {}
    display_names: dict[str, str] = {}

    for alert in alerts:
        symbol_info = SymbolValidator.identify(alert.symbol)
        grouped_alerts.setdefault(alert.symbol, []).append(alert)
        display_names.setdefault(alert.symbol, symbol_info.display_name)

    blocks = ["📋 <b>Your Active Alerts by Asset</b>\n"]

    for symbol, symbol_alerts in grouped_alerts.items():
        currency = SymbolValidator.currency(symbol)
        lines = [f"<b>{escape(display_names[symbol])}</b>"]
        lines += [f"  #{a.id} {describe_target(a, currency)}" for a in symbol_alerts]
        blocks.append("\n".join(lines) + "\n")

    blocks.append(LIST_FOOTER)
    await reply_in_parts(update.message, blocks)


LIST_FOOTER = "🔁 = repeating alert\n💡 Use /remove &lt;id&gt; to delete an alert"


def split_message(blocks: list[str], limit: int = MESSAGE_LIMIT) -> list[str]:
    """Join blocks with newlines into as few messages as fit in `limit`.

    A block is only split, at its line breaks, when it doesn't fit in a
    message on its own. Each line must be valid HTML by itself.
    """

    def length(text: str) -> int:
        return len(text.encode("utf-16-le")) // 2

    messages: list[str] = []
    current = ""
    for block in blocks:
        pieces = [block] if length(block) <= limit else block.split("\n")
        for piece in pieces:
            candidate = f"{current}\n{piece}" if current else piece
            if current and length(candidate) > limit:
                messages.append(current)
                current = piece
            else:
                current = candidate
    if current:
        messages.append(current)
    return messages


async def reply_in_parts(message, blocks: list[str]):
    for part in split_message(blocks):
        await message.reply_text(part, parse_mode="HTML")


async def cmd_remove(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if len(context.args) < 1:
        await update.message.reply_text("❌ Usage: /remove <alert_id>")
        return

    try:
        alert_id = int(context.args[0])
    except ValueError:
        await update.message.reply_text("❌ Invalid alert ID. Must be a number.")
        return

    alert = db.get_alert(alert_id)

    if not alert:
        await update.message.reply_text(f"❌ Alert #{alert_id} not found.")
        return

    if alert.user_id != user_id:
        await update.message.reply_text("❌ You can only delete your own alerts.")
        return

    if db.delete_alert(alert_id, user_id):
        await update.message.reply_text(f"✅ Alert #{alert_id} deleted.")
    else:
        await update.message.reply_text(f"❌ Failed to delete alert #{alert_id}.")


async def cmd_clear(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    alerts = db.get_user_alerts(user_id, active_only=True)

    if not alerts:
        await update.message.reply_text("📭 You have no alerts to clear.")
        return

    keyboard = [
        [
            InlineKeyboardButton(
                "✅ Yes, delete all", callback_data=f"clear_confirm_{user_id}"
            )
        ],
        [InlineKeyboardButton("❌ Cancel", callback_data=f"clear_cancel_{user_id}")],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text(
        f"⚠️ Delete all {len(alerts)} alerts?", reply_markup=reply_markup
    )


async def price_message(symbol: str) -> str:
    """Price text for a symbol. Raises LookupError if the price is unavailable."""
    symbol_info = SymbolValidator.identify(symbol)
    result = await engine.fetcher.fetch_price_async(storage_symbol(symbol_info))

    if not result.success:
        raise LookupError(f"Could not fetch price for {symbol}:\n{result.error}")

    symbol_type_emoji = {
        SymbolType.US_STOCK: "🇺🇸",
        SymbolType.ARGENTINA_STOCK: "🇦🇷",
        SymbolType.CRYPTO: "🪙",
        SymbolType.DOLLAR: "💵",
        SymbolType.UNKNOWN: "📊",
    }
    emoji = symbol_type_emoji.get(symbol_info.symbol_type, "📊")

    response = (
        f"{emoji} <b>{escape(symbol_info.display_name)}</b>\n"
        f"💰 {format_price(result.price, result.currency)}"
    )

    if result.change_24h is not None:
        change_emoji = "🟢" if result.change_24h >= 0 else "🔴"
        response += f" {change_emoji} {result.change_24h:+.2f}%"

    if symbol_info.symbol_type == SymbolType.ARGENTINA_STOCK:
        mep = await engine.fetcher.fetch_price_async("USD.MEP")
        if mep.success and mep.price > 0:
            response += (
                f"\n💵 ≈ US$ {result.price / mep.price:,.2f} "
                f"(MEP {format_price(mep.price, 'ARS')})"
            )

    return response


async def cmd_price(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) < 1:
        await update.message.reply_text("❌ Usage: /price <symbol>")
        return

    await update.message.chat.send_action("typing")

    try:
        response = await price_message(context.args[0].upper())
    except LookupError as e:
        await update.message.reply_text(f"❌ {e}")
        return

    await update.message.reply_text(response, parse_mode="HTML")


async def cmd_dolar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.chat.send_action("typing")

    loop = asyncio.get_running_loop()
    try:
        rates = await loop.run_in_executor(None, engine.fetcher.fetch_dollar_rates)
    except Exception as e:
        logger.error(f"Error fetching dollar rates: {e}")
        await update.message.reply_text("❌ Could not fetch dollar rates right now.")
        return

    lines = ["💵 <b>Argentine Dollar</b> (sell price)\n"]
    for name, (casa, display_name) in DOLLAR_RATES.items():
        if casa in rates:
            lines.append(
                f"{display_name}: {format_price(rates[casa], 'ARS')}  <code>USD.{name}</code>"
            )
    lines.append("\n💡 Example: /add USD.MEP above 1600")

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Bot-wide numbers only when ALLOWED_USER_IDS limits who can ask: a public
    # bot shouldn't tell anyone how many people use it.
    bot_wide = bool(config.ALLOWED_USER_IDS)
    stats = db.get_stats(None if bot_wide else update.effective_user.id)
    engine_status = engine.get_status()

    status_emoji = "🟢" if engine_status["engine_running"] else "🔴"

    lines = [
        f"📊 <b>{'Bot' if bot_wide else 'Your'} Statistics</b>\n",
        f"🔔 Total Alerts: {stats['total_alerts']}",
        f"✅ Active Alerts: {stats['active_alerts']}",
    ]
    if bot_wide:
        lines.append(f"👥 Users: {stats['unique_users']}")
    lines += [
        f"📈 Symbols Tracked: {stats['unique_symbols']}",
        f"⏱ Check Interval: {engine_status['check_interval']}s",
        f"{status_emoji} Engine: {'Running' if engine_status['engine_running'] else 'Stopped'}",
    ]

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    data = query.data or ""
    user_id = update.effective_user.id

    if data.startswith(("clear_confirm_", "clear_cancel")):
        # clear_cancel without a user ID comes from buttons sent before it had one.
        owner = data.rpartition("_")[2]
        if owner.lstrip("-").isdigit() and int(owner) != user_id:
            await query.answer("These are not your alerts.", show_alert=True)
            return
        await query.answer()
        if data.startswith("clear_cancel"):
            await query.edit_message_text("❌ Cancelled.")
        elif owner.lstrip("-").isdigit():
            count = db.delete_all_user_alerts(user_id)
            await query.edit_message_text(f"✅ Deleted {count} alerts.")
        return

    action, _, raw_id = data.partition("_")
    if not raw_id.isdigit():
        await query.answer()
        return

    alert = db.get_alert(int(raw_id))
    if alert is None:
        await query.answer("This alert no longer exists.", show_alert=True)
        return
    if alert.user_id != user_id:
        await query.answer("This is not your alert.", show_alert=True)
        return

    handler = {
        "delete": _button_delete,
        "rearm": _button_rearm,
        "step": _button_step,
        "price": _button_price,
    }.get(action)
    if handler is None:
        await query.answer()
        return
    await handler(query, alert)


async def _remove_buttons(query):
    """Take the buttons off the message. Fails for old messages, among others;
    the action already happened, so the user still gets its confirmation."""
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except BadRequest as e:
        logger.info(f"Could not remove the buttons: {e}")


async def _button_delete(query, alert: Alert):
    await query.answer()
    if db.delete_alert(alert.id, alert.user_id):
        await _remove_buttons(query)
        await query.message.reply_text(f"🗑 Alert #{alert.id} deleted.")
    else:
        await query.message.reply_text(f"❌ Failed to delete alert #{alert.id}.")


async def _button_rearm(query, alert: Alert):
    if alert.is_active:
        await query.answer("This alert is already active.")
        return
    try:
        check_alert_limit(db, alert.user_id, 1, config.MAX_ALERTS_PER_USER)
    except AlertLimitError as e:
        await query.answer()
        await query.message.reply_text(f"❌ {e}")
        return
    await query.answer()
    db.rearm_alert(alert.id)
    currency = SymbolValidator.currency(alert.symbol)
    back = "below" if alert.alert_type == AlertType.ABOVE else "above"
    await _remove_buttons(query)
    await query.message.reply_text(
        f"🔁 Alert #{alert.id} re-armed. Once the price moves back {back} "
        f"{format_price(alert.target_price, currency)}, I'll notify you the "
        f"next time it crosses it again."
    )


# Alerts whose "New at ±5%" press is being handled: a double tap, while the
# price is fetched, would create the follow-up alert twice.
_steps_in_flight: set[int] = set()


async def _button_step(query, alert: Alert):
    if alert.id in _steps_in_flight:
        await query.answer("Already creating it...")
        return
    _steps_in_flight.add(alert.id)
    try:
        await _create_step_alert(query, alert)
    finally:
        _steps_in_flight.discard(alert.id)


async def _create_step_alert(query, alert: Alert):
    await query.answer()
    try:
        check_alert_limit(db, alert.user_id, 1, config.MAX_ALERTS_PER_USER)
    except AlertLimitError as e:
        await query.message.reply_text(f"❌ {e}")
        return
    result = await engine.fetcher.fetch_price_async(alert.symbol)
    if not result.success:
        await query.message.reply_text(
            f"❌ Could not fetch price for {alert.symbol}. Try again later."
        )
        return

    target = next_step_target(
        alert.alert_type, alert.target_price, result.price, STEP_PERCENT
    )
    try:
        [new_alert] = db.add_alerts(
            user_id=alert.user_id,
            chat_id=alert.chat_id,
            symbol=alert.symbol,
            targets=[(alert.alert_type, target)],
            repeat=alert.repeat,
            max_active=config.MAX_ALERTS_PER_USER,
        )
    except AlertLimitError as e:
        await query.message.reply_text(f"❌ {e}")
        return
    display_name = SymbolValidator.identify(alert.symbol).display_name
    await _remove_buttons(query)
    await query.message.reply_text(
        f"✅ #{new_alert.id} • {escape(display_name)} "
        f"{describe_target(new_alert, result.currency)}\n"
        f"💰 Current: {format_price(result.price, result.currency)}",
        parse_mode="HTML",
    )


async def _button_price(query, alert: Alert):
    await query.answer()
    try:
        response = await price_message(alert.symbol)
    except LookupError as e:
        await query.message.reply_text(f"❌ {e}")
        return
    await query.message.reply_text(response, parse_mode="HTML")


def notification_keyboard(alert: Alert) -> InlineKeyboardMarkup:
    if alert.alert_type == AlertType.ABOVE:
        step_label = f"📈 New at +{STEP_PERCENT}%"
    else:
        step_label = f"📉 New at -{STEP_PERCENT}%"

    if alert.repeat:
        first = InlineKeyboardButton("🗑 Delete", callback_data=f"delete_{alert.id}")
    else:
        first = InlineKeyboardButton("🔁 Re-arm", callback_data=f"rearm_{alert.id}")

    return InlineKeyboardMarkup(
        [
            [first, InlineKeyboardButton(step_label, callback_data=f"step_{alert.id}")],
            [InlineKeyboardButton("💰 Price", callback_data=f"price_{alert.id}")],
        ]
    )


async def send_alert_notification(alert: Alert, current_price: float):
    """Send the alert message. Raises on errors worth retrying, like a network
    failure, so the alert engine keeps the notification pending."""
    symbol_info = SymbolValidator.identify(alert.symbol)
    currency = SymbolValidator.currency(alert.symbol)

    arrow = "📈" if alert.alert_type == AlertType.ABOVE else "📉"

    price_line = f"💰 Current: {format_price(current_price, currency)}"
    if alert.triggered_at:
        delay = utcnow() - alert.triggered_at
        if delay > LATE_NOTIFICATION:
            price_line = (
                f"💰 Price: {format_price(current_price, currency)} "
                f"({format_age(delay)} ago, message delayed)"
            )

    message = (
        "🔔 <b>Price Alert Triggered!</b>\n\n"
        f"#{alert.id} • {escape(symbol_info.display_name)}\n"
        f"{arrow} Went <b>{alert.alert_type.value}</b> "
        f"{format_price(alert.target_price, currency)}\n"
        f"{price_line}"
    )
    if alert.repeat:
        message += "\n🔁 Repeating: I'll notify you again the next time it crosses"

    sender = bot or Bot(token=config.TELEGRAM_BOT_TOKEN)
    try:
        await sender.send_message(
            chat_id=alert.chat_id,
            text=message,
            parse_mode="HTML",
            reply_markup=notification_keyboard(alert),
        )
    except Forbidden as e:
        # The user blocked the bot or removed it from the group. Retrying
        # won't help, and its other alerts would keep failing the same way.
        logger.warning(
            f"Can't message chat {alert.chat_id} ({e}); stopping its alerts"
        )
        if db is not None:
            db.deactivate_chat_alerts(alert.chat_id)
    except BadRequest as e:
        # The chat is gone or Telegram rejected the message: retrying won't help.
        logger.error(f"Failed to send notification for alert {alert.id}: {e}")


def format_age(delay: timedelta) -> str:
    minutes = int(delay.total_seconds() // 60)
    if minutes < 60:
        return f"{minutes} min"
    return f"{minutes // 60} h {minutes % 60} min"


def format_price(price: float, currency: str = "USD") -> str:
    if currency == "ARS":
        return f"${price:,.2f} ARS"

    if price >= 1000:
        return f"${price:,.2f}"
    elif price >= 1:
        return f"${price:.2f}"
    elif price >= 0.01:
        return f"${price:.4f}"
    else:
        return f"${price:.8f}"
