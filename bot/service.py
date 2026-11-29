import math
import re
from dataclasses import dataclass

from .database import Database, Alert, AlertType, AlertLimitError, limit_message
from data.fetchers import PriceFetcher, PriceResult
from data.symbols import SymbolInfo, SymbolValidator, SymbolType

ADD_USAGE = (
    "<symbol> <above|below> <price> [price...] [repeat]\n"
    "Several: <symbol> below 120 110 above 150\n"
    "Range: <symbol> 120 150 (creates below+above)\n"
    "Add 'repeat' to keep the alerts after they fire"
)

DIRECTIONS = {"above": AlertType.ABOVE, "below": AlertType.BELOW}
REPEAT_WORDS = {"repeat", "always"}
MAX_ALERTS_PER_COMMAND = 20


def check_alert_limit(db: Database, user_id: int, new_alerts: int, limit: int) -> None:
    """Raise AlertLimitError if `new_alerts` more would exceed `limit`.

    A limit of 0 or less means no limit. This is a quick check before slow
    work like fetching a price; Database.add_alerts checks again atomically.
    """
    if limit <= 0:
        return
    active = db.count_active_alerts(user_id)
    if active + new_alerts > limit:
        raise AlertLimitError(limit_message(limit, active))


@dataclass
class AlertSpec:
    targets: list[tuple[AlertType, float]]
    repeat: bool = False


@dataclass
class CreatedAlerts:
    display_symbol: str
    price: PriceResult
    alerts: list[Alert]


# 1,234 or 12,345,678.90: commas that group thousands.
_THOUSANDS = re.compile(r"^[1-9]\d{0,2}(,\d{3})+(\.\d+)?$")
# 33,5 or 0,08: a decimal comma, as written in Argentina.
_DECIMAL_COMMA = re.compile(r"^\d+,\d+$")


def _parse_price(value: str) -> float:
    number = value.replace("$", "")
    if "," in number:
        if _THOUSANDS.match(number):
            number = number.replace(",", "")
        elif _DECIMAL_COMMA.match(number):
            number = number.replace(",", ".")
        else:
            raise ValueError(
                f"Invalid price '{value}'. Use a point for decimals: 33.5 or 1600.50"
            )
    try:
        target = float(number)
    except ValueError:
        raise ValueError(
            f"Expected 'above', 'below' or a price, got '{value}'. "
            "Example: above 150.50"
        )
    if not math.isfinite(target) or target <= 0:
        raise ValueError(f"Invalid price '{value}'. Example: 150.50")
    return target


def parse_alert_spec(args: list[str]) -> AlertSpec:
    """Parse the arguments after the symbol.

    A direction applies to every price after it, until the next direction:
    'below 33.5 43.3 above 79.4' creates three alerts. Two bare prices
    ('120 150') create a range: below the lower and above the higher.
    'repeat' anywhere keeps the alerts active after they fire.
    """
    repeat = any(arg.lower() in REPEAT_WORDS for arg in args)
    args = [arg for arg in args if arg.lower() not in REPEAT_WORDS]

    if len(args) < 2:
        raise ValueError(f"Usage: {ADD_USAGE}")

    if args[0].lower() not in DIRECTIONS:
        prices = [_parse_price(arg) for arg in args]
        if len(prices) != 2:
            raise ValueError(
                "Start with 'above' or 'below' to add several alerts, "
                "e.g. below 120 110 above 150"
            )
        low, high = sorted(prices)
        if low == high:
            raise ValueError(
                "A range needs two different prices, e.g. 120 150. "
                "For a single alert use 'above' or 'below'"
            )
        return AlertSpec([(AlertType.BELOW, low), (AlertType.ABOVE, high)], repeat)

    targets: list[tuple[AlertType, float]] = []
    direction = None
    waiting_for_price = False
    for arg in args:
        if arg.lower() in DIRECTIONS:
            if waiting_for_price:
                raise ValueError(f"'{direction.value}' needs at least one price")
            direction = DIRECTIONS[arg.lower()]
            waiting_for_price = True
        else:
            targets.append((direction, _parse_price(arg)))
            waiting_for_price = False
    if waiting_for_price:
        raise ValueError(f"'{direction.value}' needs at least one price")

    targets = list(dict.fromkeys(targets))  # drop duplicates, keep order
    if len(targets) > MAX_ALERTS_PER_COMMAND:
        raise ValueError(f"At most {MAX_ALERTS_PER_COMMAND} alerts per command")
    return AlertSpec(targets, repeat)


def round_price(price: float) -> float:
    """Round to 2 decimals, or 4 significant digits for prices below 1."""
    if price >= 1:
        return round(price, 2)
    return float(f"{price:.4g}")


def next_step_target(
    alert_type: AlertType, target: float, current: float, percent: float = 5
) -> float:
    """Target for a follow-up alert, `percent` beyond the target or the
    current price, whichever is further along."""
    if alert_type == AlertType.ABOVE:
        return round_price(max(target, current) * (1 + percent / 100))
    return round_price(min(target, current) * (1 - percent / 100))


def storage_symbol(symbol_info: SymbolInfo) -> str:
    """Symbol as stored in the database and passed to the fetcher."""
    if symbol_info.symbol_type == SymbolType.CRYPTO:
        return symbol_info.display_name
    return symbol_info.normalized_symbol


def create_alerts(
    db: Database,
    fetcher: PriceFetcher,
    symbol: str,
    spec: AlertSpec,
    user_id: int,
    chat_id: int,
    max_active: int = 0,
) -> CreatedAlerts:
    """Validate the symbol against a live price and store the alerts.

    Raises AlertLimitError, before fetching any price, if the new alerts
    would give the user more than `max_active` active alerts.
    """
    check_alert_limit(db, user_id, len(spec.targets), max_active)
    symbol_info = SymbolValidator.identify(symbol)
    stored_symbol = storage_symbol(symbol_info)

    result = fetcher.fetch_price(stored_symbol)
    if not result.success:
        raise LookupError(f"Could not fetch price for {symbol}:\n{result.error}")

    display_symbol = (
        symbol_info.display_name
        if symbol_info.symbol_type != SymbolType.UNKNOWN
        else symbol
    )
    alerts = db.add_alerts(
        user_id=user_id,
        chat_id=chat_id,
        symbol=stored_symbol,
        targets=spec.targets,
        repeat=spec.repeat,
        max_active=max_active,
    )
    return CreatedAlerts(display_symbol, result, alerts)
