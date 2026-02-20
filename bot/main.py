import asyncio
import logging
import os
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


async def post_init(application: Application):
    logger.info("Bot initialized successfully")


async def post_shutdown(application: Application):
    logger.info("Bot shutdown complete")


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

    application = (
        Application.builder()
        .token(config.TELEGRAM_BOT_TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    setup_handlers(application, database, alert_engine)

    async def start_engine():
        await alert_engine.start()

    application.post_init = lambda app: asyncio.create_task(start_engine())

    logger.info("Starting polling...")
    application.run_polling(allowed_updates=Update)


if __name__ == "__main__":
    from telegram import Update

    main()
