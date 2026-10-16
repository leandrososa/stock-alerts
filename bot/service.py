from dataclasses import dataclass

from .database import Database, Alert, AlertType
from data.fetchers import PriceFetcher, PriceResult
from data.symbols import SymbolValidator, SymbolType

ADD_USAGE = (
    "<symbol> <above|below> <price>\n"
    "Range: <symbol> above 150 below 120\n"
    "Auto: <symbol> 120 150 (creates below+above)"
)


@dataclass
class CreatedAlerts:
    display_symbol: str
    price: PriceResult
    alerts: list[Alert]


def _parse_price(value: str) -> float:
    try:
        target = float(value.replace(",", "").replace("$", ""))
    except ValueError:
        target = 0
    if target <= 0:
        raise ValueError(f"Invalid price '{value}'. Example: 150.50")
    return target


def _parse_type(value: str) -> AlertType:
    try:
        return AlertType(value.lower())
    except ValueError:
        raise ValueError("Alert type must be 'above' or 'below'")


def parse_alert_spec(args: list[str]) -> list[tuple[AlertType, float]]:
    """Parse the arguments after the symbol into (type, price) pairs.

    Accepts '<type> <price>', '<type> <price> <type> <price>' or '<price> <price>'.
    """
    if len(args) < 2:
        raise ValueError(f"Usage: {ADD_USAGE}")

    if len(args) >= 4:
        specs = [
            (_parse_type(args[0]), _parse_price(args[1])),
            (_parse_type(args[2]), _parse_price(args[3])),
        ]
        if specs[0][0] == specs[1][0]:
            raise ValueError("Range requires one 'above' and one 'below' alert")
        return specs

    if args[0].lower() not in ("above", "below"):
        low, high = sorted((_parse_price(args[0]), _parse_price(args[1])))
        return [(AlertType.BELOW, low), (AlertType.ABOVE, high)]

    return [(_parse_type(args[0]), _parse_price(args[1]))]


def create_alerts(
    db: Database,
    fetcher: PriceFetcher,
    symbol: str,
    specs: list[tuple[AlertType, float]],
    user_id: int,
    chat_id: int,
) -> CreatedAlerts:
    """Validate the symbol against a live price and store the alerts."""
    symbol_info = SymbolValidator.identify(symbol)
    stored_symbol = (
        symbol_info.display_name
        if symbol_info.symbol_type == SymbolType.CRYPTO
        else symbol_info.normalized_symbol
    )

    result = fetcher.fetch_price(stored_symbol)
    if not result.success:
        raise LookupError(f"Could not fetch price for {symbol}:\n{result.error}")

    display_symbol = (
        symbol_info.display_name
        if symbol_info.symbol_type != SymbolType.UNKNOWN
        else symbol
    )
    alerts = [
        db.add_alert(
            user_id=user_id,
            chat_id=chat_id,
            symbol=stored_symbol,
            alert_type=alert_type,
            target_price=target_price,
        )
        for alert_type, target_price in specs
    ]
    return CreatedAlerts(display_symbol, result, alerts)
