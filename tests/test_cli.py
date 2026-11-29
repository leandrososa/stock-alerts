import pytest

from bot import cli
from config import config


@pytest.fixture
def run_cli(tmp_path, monkeypatch, fake_fetcher):
    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "alerts.db"))
    monkeypatch.setattr(
        cli, "PriceFetcher", lambda: fake_fetcher({"AAPL": 170.0, "$BTC": 80000.0})
    )

    def run(*args):
        return cli.main(["--chat-id", "42", *args])

    return run


def test_add_list_remove(run_cli, capsys):
    assert run_cli("add", "AAPL", "above", "180") == 0
    assert "Created #1 AAPL above $180.00" in capsys.readouterr().out

    assert run_cli("add", "$BTC", "48000", "52000") == 0
    out = capsys.readouterr().out
    assert "Created #2 $BTC below $48,000.00" in out
    assert "Created #3 $BTC above $52,000.00" in out

    assert run_cli("list") == 0
    out = capsys.readouterr().out
    assert "AAPL" in out and "$BTC" in out

    assert run_cli("remove", "1") == 0
    assert "Deleted alert #1." in capsys.readouterr().out


def test_remove_missing_alert(run_cli, capsys):
    assert run_cli("remove", "99") == 1
    assert "Alert #99 not found" in capsys.readouterr().err


def test_add_invalid_spec(run_cli, capsys):
    assert run_cli("add", "AAPL", "sideways", "180", "below", "100") == 1
    assert "got 'sideways'" in capsys.readouterr().err


def test_add_unknown_price(run_cli, capsys):
    assert run_cli("add", "TSLA", "above", "180") == 1
    assert "Could not fetch price" in capsys.readouterr().err


def test_empty_list(run_cli, capsys):
    assert run_cli("list") == 0
    assert "No active alerts." in capsys.readouterr().out


def test_chat_id_required(monkeypatch):
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "")
    with pytest.raises(SystemExit):
        cli.main(["list"])


def test_add_several_repeating(run_cli, capsys):
    assert run_cli("add", "AAPL", "below", "150", "140", "above", "200", "repeat") == 0
    out = capsys.readouterr().out
    assert "Created #1 AAPL below $150.00 (repeat)" in out
    assert "Created #2 AAPL below $140.00 (repeat)" in out
    assert "Created #3 AAPL above $200.00 (repeat)" in out

    assert run_cli("list") == 0
    assert capsys.readouterr().out.count("(repeat)") == 3


def test_add_warns_when_already_met(run_cli, capsys):
    assert run_cli("add", "AAPL", "below", "180", "150") == 0
    out = capsys.readouterr().out
    assert "below $180.00 (already met)" in out
    assert "below $150.00\n" in out


def test_cli_logs_are_redacted(monkeypatch):
    import logging
    import sys

    from redaction import RedactingFormatter

    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(cli, "Database", lambda path: None)
    monkeypatch.setattr(cli, "cmd_list", lambda db, chat_id, args: None)
    cli.main(["--chat-id", "42", "list"])

    installed = [h for h in root.handlers if isinstance(h.formatter, RedactingFormatter)]
    assert len(installed) == 1
    assert installed[0].stream is sys.stderr
    for handler in list(root.handlers):
        root.removeHandler(handler)


def test_list_keeps_small_prices_and_arm_state(run_cli, capsys, monkeypatch, fake_fetcher):
    monkeypatch.setattr(cli, "PriceFetcher", lambda: fake_fetcher({"$PEPE": 0.00002}))
    run_cli("add", "$PEPE", "below", "0.00001234", "repeat")
    alert_id = int(capsys.readouterr().out.split()[1].lstrip("#"))
    from bot.database import Database

    Database(config.DATABASE_PATH).disarm_alert(alert_id, 0.00001)
    run_cli("list")
    out = capsys.readouterr().out
    assert "$0.00001234" in out
    assert "(waiting to re-arm)" in out


def test_placeholder_chat_id_only_matters_when_used(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(config, "TELEGRAM_CHAT_ID", "your-chat-id")
    monkeypatch.setattr(config, "DATABASE_PATH", str(tmp_path / "alerts.db"))

    assert cli.main(["--chat-id", "42", "list"]) == 0
    with pytest.raises(SystemExit):
        cli.main(["list"])
    assert "TELEGRAM_CHAT_ID must be a number" in capsys.readouterr().err
