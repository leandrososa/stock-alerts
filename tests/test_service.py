import pytest

from bot.database import AlertType
from bot.service import create_alerts, parse_alert_spec


def test_parse_single():
    assert parse_alert_spec(["above", "150"]) == [(AlertType.ABOVE, 150.0)]
    assert parse_alert_spec(["BELOW", "$1,200.50"]) == [(AlertType.BELOW, 1200.5)]


def test_parse_auto_range_sorts_prices():
    expected = [(AlertType.BELOW, 140.0), (AlertType.ABOVE, 160.0)]
    assert parse_alert_spec(["160", "140"]) == expected
    assert parse_alert_spec(["140", "160"]) == expected


def test_parse_explicit_range():
    assert parse_alert_spec(["above", "52000", "below", "48000"]) == [
        (AlertType.ABOVE, 52000.0),
        (AlertType.BELOW, 48000.0),
    ]


@pytest.mark.parametrize(
    "args, message",
    [
        (["150"], "Usage"),
        (["sideways", "150"], "Invalid price"),  # read as a price range
        (["sideways", "150", "below", "100"], "above' or 'below"),
        (["above", "abc"], "Invalid price"),
        (["above", "-5"], "Invalid price"),
        (["above", "0"], "Invalid price"),
        (["above", "150", "above", "160"], "one 'above' and one 'below'"),
    ],
)
def test_parse_errors(args, message):
    with pytest.raises(ValueError, match=message):
        parse_alert_spec(args)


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
        db, fetcher, "$btc", [(AlertType.ABOVE, 90000.0)], user_id=1, chat_id=1
    )

    assert created.display_symbol == "$BTC"
    assert db.get_user_alerts(1)[0].symbol == "$BTC"


def test_create_fails_without_price(db, fake_fetcher):
    with pytest.raises(LookupError, match="Could not fetch price"):
        create_alerts(
            db, fake_fetcher(), "AAPL", [(AlertType.ABOVE, 1.0)], user_id=1, chat_id=1
        )
    assert db.get_user_alerts(1) == []
