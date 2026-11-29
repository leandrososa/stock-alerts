"""Manage alerts from the command line.

Alerts are stored in the same database the bot reads, and notifications are
sent to the given Telegram chat when they trigger.

    python -m bot.cli add AAPL above 150
    python -m bot.cli add '$BTC' 48000 52000
    python -m bot.cli add GGAL below 33.5 30 above 45 repeat
    python -m bot.cli list
    python -m bot.cli remove 5
"""

import argparse
import logging
import sys

from config import config
from bot.database import Database
from bot.handlers import format_price
from data.symbols import SymbolValidator
from bot.service import ADD_USAGE, parse_alert_spec, create_alerts
from data.fetchers import PriceFetcher
from redaction import redacting_handler


def cmd_add(db: Database, chat_id: int, args: argparse.Namespace):
    specs = parse_alert_spec(args.spec)
    created = create_alerts(
        db, PriceFetcher(), args.symbol.upper(), specs, user_id=chat_id, chat_id=chat_id
    )

    currency = created.price.currency
    for alert in created.alerts:
        print(
            f"Created #{alert.id} {created.display_symbol} "
            f"{alert.alert_type.value} {format_price(alert.target_price, currency)}"
            + (" (repeat)" if alert.repeat else "")
            + (
                " (already met)"
                if alert.alert_type.is_met(alert.target_price, created.price.price)
                else ""
            )
        )
    print(f"Current: {format_price(created.price.price, currency)}")


def cmd_list(db: Database, chat_id: int, args: argparse.Namespace):
    alerts = db.get_user_alerts(chat_id, active_only=True)
    if not alerts:
        print("No active alerts.")
        return

    for alert in alerts:
        # format_price keeps the digits of prices below $1, like $0.00001234
        price = format_price(alert.target_price, SymbolValidator.currency(alert.symbol))
        print(
            f"#{alert.id:<5} {alert.symbol:<10} {alert.alert_type.value:<6} {price}"
            + (" (repeat)" if alert.repeat else "")
            + ("" if alert.armed else " (waiting to re-arm)")
        )


def cmd_remove(db: Database, chat_id: int, args: argparse.Namespace):
    if not db.delete_alert(args.id, chat_id):
        raise LookupError(f"Alert #{args.id} not found.")
    print(f"Deleted alert #{args.id}.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bot.cli", description="Manage price alerts."
    )
    parser.add_argument(
        "--chat-id",
        type=int,
        help="Telegram chat/user ID to notify (default: TELEGRAM_CHAT_ID)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser(
        "add",
        help="Create a price alert",
        usage=f"%(prog)s {ADD_USAGE}",
        description="Quote crypto symbols in the shell, e.g. '$BTC'.",
    )
    add.add_argument("symbol")
    add.add_argument("spec", nargs="+")
    add.set_defaults(func=cmd_add)

    sub.add_parser("list", help="Show active alerts").set_defaults(func=cmd_list)

    remove = sub.add_parser("remove", help="Delete an alert by ID")
    remove.add_argument("id", type=int)
    remove.set_defaults(func=cmd_remove)

    args = parser.parse_args(argv)
    # Read TELEGRAM_CHAT_ID only when it's needed, so a placeholder in .env
    # doesn't break --help or an explicit --chat-id.
    if args.chat_id is None:
        chat_id = config.TELEGRAM_CHAT_ID.strip()
        if not chat_id:
            parser.error(
                "chat ID required: pass --chat-id or set TELEGRAM_CHAT_ID "
                "(your Telegram user ID, e.g. from @userinfobot)"
            )
        try:
            args.chat_id = int(chat_id)
        except ValueError:
            parser.error(f"TELEGRAM_CHAT_ID must be a number, got {chat_id!r}")

    # Fetcher errors include request URLs, which can carry the CoinGecko key.
    logging.basicConfig(level=logging.WARNING, handlers=[redacting_handler(sys.stderr)])
    try:
        args.func(Database(config.DATABASE_PATH), args.chat_id, args)
    except (ValueError, LookupError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
