import logging
from datetime import datetime
from typing import Optional

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)

from .database import Database, Alert, AlertType
from .alerts import AlertEngine
from data.symbols import SymbolValidator, SymbolType
from data.fetchers import PriceResult
from config import config

logger = logging.getLogger(__name__)

db: Optional[Database] = None
engine: Optional[AlertEngine] = None


def setup_handlers(
    application: Application, database: Database, alert_engine: AlertEngine
):
    global db, engine
    db = database
    engine = alert_engine

    application.add_handler(CommandHandler("start", cmd_start))
    application.add_handler(CommandHandler("help", cmd_help))
    application.add_handler(CommandHandler("add", cmd_add))
    application.add_handler(CommandHandler("list", cmd_list))
    application.add_handler(CommandHandler("alerts", cmd_list))
    application.add_handler(CommandHandler("listgroup", cmd_listgroup))
    application.add_handler(CommandHandler("remove", cmd_remove))
    application.add_handler(CommandHandler("delete", cmd_remove))
    application.add_handler(CommandHandler("price", cmd_price))
    application.add_handler(CommandHandler("p", cmd_price))
    application.add_handler(CommandHandler("clear", cmd_clear))
    application.add_handler(CommandHandler("stats", cmd_stats))

    application.add_handler(
        CallbackQueryHandler(callback_delete_alert, pattern=r"^delete_(\d+)$")
    )


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    welcome = r"""
🚀 *Welcome to Price Alert Bot\!*

Track prices for:
• 🇺🇸 US Stocks \(AAPL, TSLA, etc\.\)
• 🇦🇷 Argentina Stocks \(GGAL\.BA, YPFD\.BA\)
• 🪙 Crypto \($BTC, $ETH, $SOL\)

*Quick Start:*
/add AAPL above 150 \- Alert when Apple goes above $150
/add GGAL\.BA below 500 \- Alert when GGAL drops below 500 ARS
/add $BTC above 50000 \- Alert when Bitcoin goes above $50k

Type /help for all commands\.
"""
    await update.message.reply_text(welcome, parse_mode="MarkdownV2")


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    help_text = r"""
📚 *Available Commands:*

*Alerts:*
/add \<symbol\> \<above\|below\> \<price\>
   Create a price alert
   Example: /add AAPL above 150
   Range: /add AAPL above 150 below 120
   Auto: /add AAPL 120 150 \(creates below\+above\)
   Tip: for less common crypto, use $ prefix \(e\.g\. /add $HBAR 0\.06 0\.08\)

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
   Short: /p BTC
   Tip: /price $HBAR for less common crypto

*Info:*
/stats \- Bot statistics
/help \- This message

*Supported Assets:*
• US Stocks: AAPL, TSLA, NVDA\.\.\.
• Argentina: GGAL\.BA, YPFD\.BA\.\.\.
• Crypto: $BTC, $ETH, $SOL\.\.\.
"""
    await update.message.reply_text(help_text, parse_mode="MarkdownV2")


async def cmd_add(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id

    if len(context.args) < 2:
        await update.message.reply_text(
            "❌ Usage: /add <symbol> <above|below> <price>\n"
            "Example: /add AAPL above 150\n"
            "Range: /add AAPL above 150 below 120\n"
            "Auto: /add AAPL 120 150"
        )
        return

    symbol = context.args[0].upper()
    alert_type_str = context.args[1].lower()
    price_str = context.args[2] if len(context.args) >= 3 else None

    second_alert_type = None
    second_price_str = None
    if len(context.args) >= 5:
        second_alert_type = context.args[3].lower()
        second_price_str = context.args[4]
    elif len(context.args) >= 3 and alert_type_str not in ("above", "below"):
        second_alert_type = "auto"
        second_price_str = context.args[2]
        price_str = context.args[1]

    def _parse_price(value: str) -> Optional[float]:
        try:
            target = float(value.replace(",", "").replace("$", ""))
            if target <= 0:
                raise ValueError("Price must be positive")
            return target
        except ValueError:
            return None

    target_price = _parse_price(price_str) if price_str else None
    if target_price is None:
        await update.message.reply_text("❌ Invalid price. Example: 150.50")
        return

    if second_alert_type is not None or second_price_str is not None:
        if second_alert_type == "auto":
            second_target = _parse_price(second_price_str)
            if second_target is None:
                await update.message.reply_text(
                    "❌ Invalid second price. Example: 150.50"
                )
                return
            low = min(target_price, second_target)
            high = max(target_price, second_target)
            alert_type = AlertType.BELOW
            target_price = low
            second_alert_type = "above"
            second_target = high
        else:
            if alert_type_str not in ("above", "below"):
                await update.message.reply_text(
                    "❌ Alert type must be 'above' or 'below'"
                )
                return
            if second_alert_type not in ("above", "below"):
                await update.message.reply_text(
                    "❌ Second alert type must be 'above' or 'below'"
                )
                return
            if second_alert_type == alert_type_str:
                await update.message.reply_text(
                    "❌ Range requires one 'above' and one 'below' alert"
                )
                return
            second_target = _parse_price(second_price_str)
            if second_target is None:
                await update.message.reply_text(
                    "❌ Invalid second price. Example: 150.50"
                )
                return
            alert_type = AlertType.ABOVE if alert_type_str == "above" else AlertType.BELOW
    else:
        if alert_type_str not in ("above", "below"):
            await update.message.reply_text(
                "❌ Alert type must be 'above' or 'below'"
            )
            return
        alert_type = AlertType.ABOVE if alert_type_str == "above" else AlertType.BELOW
        second_target = None

    symbol_info = SymbolValidator.identify(symbol)

    if symbol_info.symbol_type == SymbolType.UNKNOWN:
        await update.message.reply_text(
            f"⚠️ Unknown symbol type: {symbol}\nI'll try to fetch it anyway..."
        )

    fetch_symbol = (
        symbol_info.display_name
        if symbol_info.symbol_type == SymbolType.CRYPTO
        else symbol_info.normalized_symbol
    )
    result = engine.check_price_now(fetch_symbol)

    if not result.success:
        await update.message.reply_text(
            f"❌ Could not fetch price for {symbol}:\n{result.error}\n\n"
            "Please check the symbol and try again."
        )
        return

    display_symbol = (
        symbol_info.display_name
        if symbol_info.symbol_type != SymbolType.UNKNOWN
        else symbol
    )

    stored_symbol = (
        symbol_info.display_name
        if symbol_info.symbol_type == SymbolType.CRYPTO
        else symbol_info.normalized_symbol
    )
    alert = db.add_alert(
        user_id=user_id,
        chat_id=chat_id,
        symbol=stored_symbol,
        alert_type=alert_type,
        target_price=target_price,
    )

    second_alert = None
    if second_target is not None:
        second_alert_type_enum = (
            AlertType.ABOVE if second_alert_type == "above" else AlertType.BELOW
        )
        second_alert = db.add_alert(
            user_id=user_id,
            chat_id=chat_id,
            symbol=stored_symbol,
            alert_type=second_alert_type_enum,
            target_price=second_target,
        )

    arrow = "📈" if alert_type == AlertType.ABOVE else "📉"
    price_fmt = format_price(result.price, result.currency)
    target_fmt = format_price(target_price, result.currency)

    response = (
        f"✅ *Alert Created*\n\n"
        f"#{alert.id} • {display_symbol}\n"
        f"{arrow} Alert when price goes *{alert_type.value}* {target_fmt}\n"
        f"💰 Current: {price_fmt}"
    )

    if second_alert is not None:
        second_arrow = "📈" if second_alert.alert_type == AlertType.ABOVE else "📉"
        second_target_fmt = format_price(second_target, result.currency)
        response += (
            f"\n#{second_alert.id} • {display_symbol}\n"
            f"{second_arrow} Alert when price goes *{second_alert.alert_type.value}* "
            f"{second_target_fmt}"
        )

    if result.change_24h is not None:
        change_emoji = "🟢" if result.change_24h >= 0 else "🔴"
        response += f" {change_emoji} {result.change_24h:+.2f}%"

    await update.message.reply_text(response, parse_mode="Markdown")


async def cmd_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    alerts = db.get_user_alerts(user_id, active_only=True)

    if not alerts:
        await update.message.reply_text(
            "📭 You have no active alerts.\nUse /add to create one!"
        )
        return

    lines = ["📋 *Your Active Alerts*\n"]

    for alert in alerts:
        symbol_info = SymbolValidator.identify(alert.symbol)
        arrow = "📈" if alert.alert_type == AlertType.ABOVE else "📉"

        lines.append(
            f"#{alert.id} • {symbol_info.display_name}\n"
            f"  {arrow} {alert.alert_type.value} ${alert.target_price:,.2f}\n"
            f"  📅 {alert.created_at.strftime('%Y-%m-%d %H:%M')}\n"
        )

    lines.append(f"\n💡 Use /remove <id> to delete an alert")

    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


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

    lines = ["📋 *Your Active Alerts by Asset*\n"]

    for symbol, symbol_alerts in grouped_alerts.items():
        lines.append(f"*{display_names[symbol]}*")

        for alert in symbol_alerts:
            arrow = "📈" if alert.alert_type == AlertType.ABOVE else "📉"
            lines.append(
                f"  #{alert.id} {arrow} {alert.alert_type.value} "
                f"${alert.target_price:,.2f}"
            )

        lines.append("")

    lines.append("💡 Use /remove <id> to delete an alert")

    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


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
        [InlineKeyboardButton("❌ Cancel", callback_data="clear_cancel")],
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    await update.message.reply_text(
        f"⚠️ Delete all {len(alerts)} alerts?", reply_markup=reply_markup
    )


async def cmd_price(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) < 1:
        await update.message.reply_text("❌ Usage: /price <symbol>")
        return

    symbol = context.args[0].upper()
    symbol_info = SymbolValidator.identify(symbol)

    await update.message.chat.send_action("typing")

    fetch_symbol = (
        symbol_info.display_name
        if symbol_info.symbol_type == SymbolType.CRYPTO
        else symbol_info.normalized_symbol
    )
    result = engine.check_price_now(fetch_symbol)

    if not result.success:
        await update.message.reply_text(
            f"❌ Could not fetch price for {symbol}:\n{result.error}"
        )
        return

    display_symbol = symbol_info.display_name
    price_fmt = format_price(result.price, result.currency)

    symbol_type_emoji = {
        SymbolType.US_STOCK: "🇺🇸",
        SymbolType.ARGENTINA_STOCK: "🇦🇷",
        SymbolType.CRYPTO: "🪙",
        SymbolType.UNKNOWN: "📊",
    }

    emoji = symbol_type_emoji.get(symbol_info.symbol_type, "📊")

    response = f"{emoji} *{display_symbol}*\n💰 {price_fmt}"

    if result.change_24h is not None:
        change_emoji = "🟢" if result.change_24h >= 0 else "🔴"
        response += f" {change_emoji} {result.change_24h:+.2f}%"

    await update.message.reply_text(response, parse_mode="Markdown")


async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    stats = db.get_stats()
    engine_status = engine.get_status()

    status_emoji = "🟢" if engine_status["engine_running"] else "🔴"

    response = (
        f"📊 *Bot Statistics*\n\n"
        f"🔔 Total Alerts: {stats['total_alerts']}\n"
        f"✅ Active Alerts: {stats['active_alerts']}\n"
        f"👥 Users: {stats['unique_users']}\n"
        f"📈 Symbols Tracked: {stats['unique_symbols']}\n"
        f"⏱ Check Interval: {engine_status['check_interval']}s\n"
        f"{status_emoji} Engine: {'Running' if engine_status['engine_running'] else 'Stopped'}"
    )

    await update.message.reply_text(response, parse_mode="Markdown")


async def callback_delete_alert(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    data = query.data

    if data.startswith("delete_"):
        alert_id = int(data.split("_")[1])
        user_id = update.effective_user.id

        if db.delete_alert(alert_id, user_id):
            await query.edit_message_text(f"✅ Alert #{alert_id} deleted.")
        else:
            await query.edit_message_text(f"❌ Failed to delete alert #{alert_id}.")
    elif data == "clear_cancel":
        await query.edit_message_text("❌ Cancelled.")
    elif data.startswith("clear_confirm_"):
        user_id = int(data.split("_")[-1])
        count = db.delete_all_user_alerts(user_id)
        await query.edit_message_text(f"✅ Deleted {count} alerts.")


async def send_alert_notification(alert: Alert, current_price: float):
    symbol_info = SymbolValidator.identify(alert.symbol)

    arrow = "📈" if alert.alert_type == AlertType.ABOVE else "📉"

    message = (
        r"🔔 *Price Alert Triggered\!*" + "\n\n"
        f"#{alert.id} • {symbol_info.display_name}\n"
        f"{arrow} Went *{alert.alert_type.value}* ${alert.target_price:,.2f}\n"
        f"💰 Current: ${current_price:,.2f}"
    )

    try:
        from telegram import Bot

        bot = Bot(token=config.TELEGRAM_BOT_TOKEN)
        await bot.send_message(
            chat_id=alert.chat_id, text=message, parse_mode="Markdown"
        )
    except Exception as e:
        logger.error(f"Failed to send notification: {e}")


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
