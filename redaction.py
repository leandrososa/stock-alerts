"""Keep the API key and the bot token out of logs and user-facing errors."""

import logging
import re

from config import config

# pycoingecko sends its API key as a query parameter, and requests puts the
# full URL in its exception messages.
_API_KEY_PARAM = re.compile(r"(x_cg_(?:demo|pro)_api_key=)[^&\s'\"]+")


def redact(text: str) -> str:
    text = _API_KEY_PARAM.sub(r"\1***", text)
    for secret in (config.COINGECKO_API_KEY, config.TELEGRAM_BOT_TOKEN):
        if secret:
            text = text.replace(secret, "***")
    return text


class RedactingFormatter(logging.Formatter):
    """Applies redact() to every formatted record, tracebacks included."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def redacting_handler(stream, fmt: str = "%(levelname)s - %(name)s - %(message)s"):
    """A log handler for the given stream that applies redact() to every record."""
    handler = logging.StreamHandler(stream)
    handler.setFormatter(RedactingFormatter(fmt))
    return handler
