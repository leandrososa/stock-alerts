import math
import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


def _parse_user_ids(value: str) -> frozenset[int]:
    """Telegram user IDs separated by commas or spaces."""
    ids = set()
    for part in value.replace(",", " ").split():
        try:
            ids.add(int(part))
        except ValueError:
            raise ValueError(
                f"ALLOWED_USER_IDS must list numeric Telegram user IDs, got {part!r}"
            ) from None
    return frozenset(ids)


def _number_env(name: str, default: str, kind=int, minimum=None, below=None):
    """A numeric setting. Empty means the default; out-of-range values fail
    at startup instead of misbehaving later."""
    raw = os.getenv(name, "").strip() or default
    try:
        value = kind(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number, got {raw!r}") from None
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number, got {raw!r}")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be at least {minimum}, got {raw!r}")
    if below is not None and value >= below:
        raise ValueError(f"{name} must be below {below}, got {raw!r}")
    return value


@dataclass
class Config:
    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "")
    CHECK_INTERVAL_SECONDS: int = _number_env("CHECK_INTERVAL_SECONDS", "120", minimum=1)
    DATABASE_PATH: str = os.getenv("DATABASE_PATH", "alerts.db")
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
    # How far (in %) the price must move back past the target before a fired
    # alert can fire again. Avoids repeated messages when the price hovers.
    # Below 0 a repeating alert would re-arm and fire on every check; at 100
    # an "above" alert could never re-arm.
    REARM_MARGIN_PERCENT: float = _number_env(
        "REARM_MARGIN_PERCENT", "1", kind=float, minimum=0, below=100
    )
    # Only these Telegram users can use the bot. Empty: anyone can.
    ALLOWED_USER_IDS: frozenset[int] = _parse_user_ids(os.getenv("ALLOWED_USER_IDS", ""))
    # Most active alerts one user can have. 0: no limit.
    MAX_ALERTS_PER_USER: int = _number_env("MAX_ALERTS_PER_USER", "100", minimum=0)

    COINGECKO_API_KEY: str = os.getenv("COINGECKO_API_KEY", "")
    COINGECKO_API_BASE_URL: str = os.getenv("COINGECKO_API_BASE_URL", "")
    COINGECKO_API_KEY_TYPE: str = os.getenv("COINGECKO_API_KEY_TYPE", "auto")

    @property
    def is_configured(self) -> bool:
        return bool(self.TELEGRAM_BOT_TOKEN)


config = Config()
