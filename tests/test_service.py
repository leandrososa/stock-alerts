import pytest

from bot.database import AlertType
from bot.service import (
    AlertLimitError,
    AlertSpec,
    check_alert_limit,
    create_alerts,
    next_step_target,
    parse_alert_spec,
    round_price,
)


def test_parse_single():
    assert parse_alert_spec(["above", "150"]) == AlertSpec([(AlertType.ABOVE, 150.0)])
    assert parse_alert_spec(["BELOW", "$1,200.50"]).targets == [
        (AlertType.BELOW, 1200.5)
    ]


def test_parse_auto_range_sorts_prices():
    expected = [(AlertType.BELOW, 140.0), (AlertType.ABOVE, 160.0)]
    assert parse_alert_spec(["160", "140"]).targets == expected
    assert parse_alert_spec(["140", "160"]).targets == expected


def test_parse_explicit_range():
    assert parse_alert_spec(["above", "52000", "below", "48000"]).targets == [
        (AlertType.ABOVE, 52000.0),
        (AlertType.BELOW, 48000.0),
    ]


def test_parse_several_prices_per_direction():
    assert parse_alert_spec(["below", "33.5", "43.3", "above", "79.4"]).targets == [
        (AlertType.BELOW, 33.5),
        (AlertType.BELOW, 43.3),
        (AlertType.ABOVE, 79.4),
    ]
    assert parse_alert_spec(["above", "150", "above", "160"]).targets == [
        (AlertType.ABOVE, 150.0),
        (AlertType.ABOVE, 160.0),
    ]


def test_parse_drops_duplicates():
    assert parse_alert_spec(["above", "150", "150", "above", "150"]).targets == [
        (AlertType.ABOVE, 150.0)
    ]


@pytest.mark.parametrize(
    "args",
    [
        ["above", "150", "repeat"],
        ["repeat", "above", "150"],
        ["ABOVE", "150", "Always"],
    ],
)
def test_parse_repeat(args):
    spec = parse_alert_spec(args)
    assert spec == AlertSpec([(AlertType.ABOVE, 150.0)], repeat=True)


def test_parse_without_repeat():
    assert not parse_alert_spec(["120", "150"]).repeat


@pytest.mark.parametrize(
    "args, message",
    [
        (["150"], "Usage"),
        (["above", "repeat"], "Usage"),
        (["sideways", "150"], "got 'sideways'"),
        (["sideways", "150", "below", "100"], "got 'sideways'"),
        (["above", "abc"], "got 'abc'"),
        (["above", "-5"], "Invalid price"),
        (["above", "0"], "Invalid price"),
        (["above", "nan"], "Invalid price"),
        (["150", "150"], "two different prices"),
        (["above", "1,2,3"], "Use a point for decimals"),
        (["above", "1,23.4"], "Use a point for decimals"),
        (["below", "inf"], "Invalid price"),
        (["below", "-inf"], "Invalid price"),
        (["above", "1e500"], "Invalid price"),
        (["120", "150", "180"], "Start with 'above' or 'below'"),
        (["above", "below", "100"], "'above' needs at least one price"),
        (["below", "100", "below", "above", "5"], "'below' needs at least one price"),
        (["below", "100", "above"], "'above' needs at least one price"),
        (["above", *[str(n) for n in range(1, 22)]], "At most 20"),
    ],
)
def test_parse_errors(args, message):
    with pytest.raises(ValueError, match=message):
        parse_alert_spec(args)


@pytest.mark.parametrize(
    "alert_type, target, current, expected",
    [
        (AlertType.ABOVE, 100.0, 101.0, 106.05),  # from current, it went further
        (AlertType.ABOVE, 100.0, 99.0, 105.0),  # from target
        (AlertType.BELOW, 100.0, 90.0, 85.5),
        (AlertType.BELOW, 100.0, 101.0, 95.0),
        (AlertType.ABOVE, 0.07, 0.07, 0.0735),
    ],
)
def test_next_step_target(alert_type, target, current, expected):
    assert next_step_target(alert_type, target, current) == expected


def test_round_price():
    assert round_price(1234.5678) == 1234.57
    assert round_price(0.0123456) == 0.01235


def test_create_stock_alerts(db, fake_fetcher):
    fetcher = fake_fetcher({"AAPL": 170.0})
    created = create_alerts(
        db, fetcher, "aapl", parse_alert_spec(["150", "200"]), user_id=1, chat_id=1
    )

    assert created.display_symbol == "AAPL"
    assert created.price.price == 170.0
    assert [(a.alert_type, a.target_price) for a in created.alerts] == [
        (AlertType.BELOW, 150.0),
        (AlertType.ABOVE, 200.0),
    ]
    assert len(db.get_user_alerts(1)) == 2


def test_create_crypto_alert_stores_display_symbol(db, fake_fetcher):
    fetcher = fake_fetcher({"$BTC": 80000.0})
    created = create_alerts(
        db, fetcher, "$btc", AlertSpec([(AlertType.ABOVE, 90000.0)]), user_id=1, chat_id=1
    )

    assert created.display_symbol == "$BTC"
    assert db.get_user_alerts(1)[0].symbol == "$BTC"


def test_create_fails_without_price(db, fake_fetcher):
    with pytest.raises(LookupError, match="Could not fetch price"):
        create_alerts(
            db, fake_fetcher(), "AAPL", AlertSpec([(AlertType.ABOVE, 1.0)]), user_id=1, chat_id=1
        )
    assert db.get_user_alerts(1) == []


def test_create_several_repeating_alerts(db, fake_fetcher):
    fetcher = fake_fetcher({"GGAL": 40.0})
    spec = parse_alert_spec(["below", "33.5", "30", "above", "45", "repeat"])
    created = create_alerts(db, fetcher, "ggal", spec, user_id=1, chat_id=1)

    assert len(created.alerts) == 3
    stored = db.get_user_alerts(1)
    assert len(stored) == 3
    assert all(a.repeat for a in stored)


def test_create_dollar_alert_stores_normalized_symbol(db, fake_fetcher):
    fetcher = fake_fetcher({"USD.MEP": 1500.0}, currency="ARS")
    created = create_alerts(
        db, fetcher, "dolar.mep", parse_alert_spec(["above", "1600"]), 1, 1
    )

    assert created.display_symbol == "Dólar MEP"
    assert db.get_user_alerts(1)[0].symbol == "USD.MEP"


def test_create_respects_active_alert_limit(db, fake_fetcher):
    fetcher = fake_fetcher({"AAPL": 170.0})
    db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 180.0)

    with pytest.raises(AlertLimitError, match="at most 2 active alerts and you have 1"):
        create_alerts(
            db, fetcher, "AAPL", parse_alert_spec(["150", "200"]), 1, 1, max_active=2
        )
    assert len(db.get_user_alerts(1)) == 1

    # Another user's alerts don't count, and 0 means no limit
    create_alerts(db, fetcher, "AAPL", parse_alert_spec(["150", "200"]), 2, 2, max_active=2)
    create_alerts(db, fetcher, "AAPL", parse_alert_spec(["150", "200"]), 1, 1, max_active=0)
    assert len(db.get_user_alerts(1)) == 3


def test_inactive_alerts_do_not_count_toward_limit(db):
    alert = db.add_alert(1, 1, "AAPL", AlertType.ABOVE, 180.0)
    db.deactivate_alert(alert.id)
    check_alert_limit(db, 1, 1, limit=1)


@pytest.mark.parametrize(
    "text, price",
    [
        ("33,5", 33.5),  # decimal comma, as written in Argentina
        ("0,08", 0.08),
        ("1,600", 1600.0),  # thousands
        ("12,345,678.90", 12345678.9),
        ("$1,234.5", 1234.5),
        ("150.50", 150.5),
    ],
)
def test_parse_price_formats(text, price):
    assert parse_alert_spec(["below", text]).targets == [(AlertType.BELOW, price)]
