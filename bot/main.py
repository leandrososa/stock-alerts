import logging
import sys

from telegram.ext import Application

from config import config
from bot.database import Database
from bot.alerts import AlertEngine
from bot.handlers import setup_handlers, send_alert_notification
from data.fetchers import PriceFetcher

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=getattr(logging, config.LOG_LEVEL.upper(), logging.INFO),
    handlers=[logging.StreamHandler(sys.stdout)],
)

logger = logging.getLogger(__name__)


def main():
    if not config.is_configured:
        logger.error(
            "TELEGRAM_BOT_TOKEN not set. Please set it in environment variables."
        )
        sys.exit(1)

    logger.info("Starting Price Alert Bot...")
    logger.info(f"Database: {config.DATABASE_PATH}")
    logger.info(f"Check interval: {config.CHECK_INTERVAL_SECONDS}s")

    database = Database(config.DATABASE_PATH)
    price_fetcher = PriceFetcher()
    alert_engine = AlertEngine(database, price_fetcher)

    alert_engine.set_notification_callback(send_alert_notification)

    application = Application.builder().token(config.TELEGRAM_BOT_TOKEN).build()

    setup_handlers(application, database, alert_engine)

    async def on_init(app):
        logger.info("Bot initialized successfully")
        await alert_engine.start()

    application.post_init = on_init

    logger.info("Starting polling...")
    application.run_polling()


if __name__ == "__main__":
    main()
