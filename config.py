import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass
class Config:
    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "")
    CHECK_INTERVAL_SECONDS: int = int(os.getenv("CHECK_INTERVAL_SECONDS", "120"))
    DATABASE_PATH: str = os.getenv("DATABASE_PATH", "alerts.db")
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
    # How far (in %) the price must move back past the target before a fired
    # alert can fire again. Avoids repeated messages when the price hovers.
    REARM_MARGIN_PERCENT: float = float(os.getenv("REARM_MARGIN_PERCENT", "1"))

    COINGECKO_API_KEY: str = os.getenv("COINGECKO_API_KEY", "")
    COINGECKO_API_BASE_URL: str = os.getenv("COINGECKO_API_BASE_URL", "")
    COINGECKO_API_KEY_TYPE: str = os.getenv("COINGECKO_API_KEY_TYPE", "auto")

    @property
    def is_configured(self) -> bool:
        return bool(self.TELEGRAM_BOT_TOKEN)


config = Config()
