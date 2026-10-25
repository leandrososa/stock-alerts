import pytest

from data.symbols import SymbolType, SymbolValidator


@pytest.mark.parametrize("symbol", ["AAPL", "tsla", " NVDA "])
def test_us_stock(symbol):
    info = SymbolValidator.identify(symbol)
    assert info.symbol_type == SymbolType.US_STOCK
    assert info.normalized_symbol == symbol.strip().upper()


@pytest.mark.parametrize("symbol", ["GGAL.BA", "ypfd.ba"])
def test_argentina_stock(symbol):
    info = SymbolValidator.identify(symbol)
    assert info.symbol_type == SymbolType.ARGENTINA_STOCK
    assert info.normalized_symbol == symbol.upper()


@pytest.mark.parametrize(
    "symbol, coingecko_id",
    [
        ("$BTC", "bitcoin"),
        ("$eth", "ethereum"),
        ("$HBAR", "hedera-hashgraph"),
        ("BTC", "bitcoin"),  # common coins work without the $ prefix
        ("¢SOL", "solana"),
    ],
)
def test_known_crypto(symbol, coingecko_id):
    info = SymbolValidator.identify(symbol)
    assert info.symbol_type == SymbolType.CRYPTO
    assert info.coingecko_id == coingecko_id
    assert info.display_name == "$" + symbol.lstrip("$¢").upper()


def test_unknown_crypto_uses_coingecko_id():
    info = SymbolValidator.identify("$render-token")
    assert info.symbol_type == SymbolType.CRYPTO
    assert info.coingecko_id == "render-token"


def test_unknown_symbol():
    info = SymbolValidator.identify("BRK-B")
    assert info.symbol_type == SymbolType.UNKNOWN


def test_helpers():
    assert SymbolValidator.is_crypto("$ETH")
    assert not SymbolValidator.is_crypto("AAPL")
    assert SymbolValidator.is_argentina("GGAL.BA")
    assert SymbolValidator.get_coingecko_id("AAPL") is None
