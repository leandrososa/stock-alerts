import pytest

from bot.handlers import format_price


@pytest.mark.parametrize(
    "price, currency, expected",
    [
        (50000, "USD", "$50,000.00"),
        (150.5, "USD", "$150.50"),
        (0.0773, "USD", "$0.0773"),
        (0.00001234, "USD", "$0.00001234"),
        (6235, "ARS", "$6,235.00 ARS"),
    ],
)
def test_format_price(price, currency, expected):
    assert format_price(price, currency) == expected
