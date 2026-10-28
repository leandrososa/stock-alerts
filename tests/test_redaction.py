import logging
import sys

from config import config
from redaction import RedactingFormatter, redact


def test_redact_removes_coingecko_key_and_bot_token(monkeypatch):
    monkeypatch.setattr(config, "COINGECKO_API_KEY", "CG-secretkey123")
    monkeypatch.setattr(config, "TELEGRAM_BOT_TOKEN", "123:bot-token")
    text = (
        "403 Client Error: Forbidden for url: https://pro-api.coingecko.com/api/v3/"
        "simple/price?ids=bitcoin&x_cg_pro_api_key=CG-secretkey123 (bot 123:bot-token)"
    )
    assert redact(text) == (
        "403 Client Error: Forbidden for url: https://pro-api.coingecko.com/api/v3/"
        "simple/price?ids=bitcoin&x_cg_pro_api_key=*** (bot ***)"
    )


def test_redact_hides_key_parameters_even_without_configured_key(monkeypatch):
    monkeypatch.setattr(config, "COINGECKO_API_KEY", "")
    assert redact("?x_cg_demo_api_key=abc&ids=eth") == "?x_cg_demo_api_key=***&ids=eth"


def test_formatter_redacts_tracebacks(monkeypatch):
    monkeypatch.setattr(config, "COINGECKO_API_KEY", "CG-secretkey123")
    try:
        raise ValueError("url: /simple/price?x_cg_pro_api_key=CG-secretkey123")
    except ValueError:
        record = logging.LogRecord(
            "test", logging.ERROR, __file__, 1, "fetch failed", None, sys.exc_info()
        )
    output = RedactingFormatter("%(message)s").format(record)
    assert "fetch failed" in output and "ValueError" in output
    assert "CG-secretkey123" not in output
