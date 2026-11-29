import logging
import os
import sys

from telegram import BotCommand
from telegram.ext import Application

from config import config
from bot.database import Database
from bot.alerts import AlertEngine
from bot.handlers import setup_handlers, send_alert_notification
from data.fetchers import PriceFetcher
from redaction import redacting_handler

_log_handler = redacting_handler(
    sys.stdout, "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logging.basicConfig(
    level=getattr(logging, config.LOG_LEVEL.upper(), logging.INFO),
    handlers=[_log_handler],
)
# httpx logs every request URL at INFO, and Telegram URLs contain the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


def main():
    if not config.is_configured:
        logger.error(
            "TELEGRAM_BOT_TOKEN not set. Please set it in environment variables."
        )
        sys.exit(1)

    logger.info("Starting Price Alert Bot...")
    logger.info(f"Check interval: {config.CHECK_INTERVAL_SECONDS}s")
    if config.ALLOWED_USER_IDS:
        logger.info(f"Access limited to {len(config.ALLOWED_USER_IDS)} Telegram user(s)")
    else:
        logger.warning("ALLOWED_USER_IDS is not set: anyone who finds the bot can use it")

    database = Database(config.DATABASE_PATH)
    stats = database.get_stats()
    logger.info(
        f"Database: {os.path.abspath(database.db_path)} "
        f"({stats['active_alerts']} active alerts, "
        f"{len(database.get_pending_notifications())} notifications to send)"
    )
    price_fetcher = PriceFetcher()
    alert_engine = AlertEngine(database, price_fetcher)

    alert_engine.set_notification_callback(send_alert_notification)

    application = Application.builder().token(config.TELEGRAM_BOT_TOKEN).build()

    setup_handlers(application, database, alert_engine)

    async def on_init(app):
        await app.bot.set_my_commands(
            [
                BotCommand("start", "Welcome message"),
                BotCommand("help", "Show all commands"),
                BotCommand("add", "Create one or more price alerts"),
                BotCommand("list", "Show your alerts"),
                BotCommand("listgroup", "Show alerts grouped by asset"),
                BotCommand("remove", "Delete an alert by ID"),
                BotCommand("price", "Check current price"),
                BotCommand("dolar", "Argentine dollar rates"),
                BotCommand("clear", "Delete all alerts"),
                BotCommand("stats", "Bot statistics"),
            ]
        )
        logger.info("Bot initialized successfully")
        await alert_engine.start()

    async def on_shutdown(app):
        await alert_engine.stop()

    application.post_init = on_init
    application.post_shutdown = on_shutdown

    logger.info("Starting polling...")
    application.run_polling()


if __name__ == "__main__":
    main()
