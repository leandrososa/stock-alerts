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
        ("BITCOIN", "bitcoin"),  # full coin names work without the $ prefix
        ("$FET", "fetch-ai"),
        ("¢SOL", "solana"),
    ],
)
def test_known_crypto(symbol, coingecko_id):
    info = SymbolValidator.identify(symbol)
    assert info.symbol_type == SymbolType.CRYPTO
    assert info.coingecko_id == coingecko_id
    assert info.display_name == "$" + symbol.lstrip("$¢").upper()


@pytest.mark.parametrize("symbol", ["BTC", "ETH", "LTC", "VET", "COMP", "SAND", "SOL", "LINK"])
def test_coin_tickers_without_prefix_are_us_stocks(symbol):
    # Real US tickers. Treating them as coins left no way to ask for the stock.
    assert SymbolValidator.identify(symbol).symbol_type == SymbolType.US_STOCK
    assert SymbolValidator.identify("$" + symbol).symbol_type == SymbolType.CRYPTO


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


@pytest.mark.parametrize(
    "symbol, normalized, display",
    [
        ("USD.MEP", "USD.MEP", "Dólar MEP"),
        ("usd.ccl", "USD.CCL", "Dólar CCL"),
        ("DOLAR.BLUE", "USD.BLUE", "Dólar Blue"),
        ("usd/oficial", "USD.OFICIAL", "Dólar Oficial"),
    ],
)
def test_dollar_rates(symbol, normalized, display):
    info = SymbolValidator.identify(symbol)
    assert info.symbol_type == SymbolType.DOLLAR
    assert info.normalized_symbol == normalized
    assert info.display_name == display


def test_dollar_names_without_prefix_are_stocks():
    assert SymbolValidator.identify("CCL").symbol_type == SymbolType.US_STOCK
    assert SymbolValidator.identify("USD.FOO").symbol_type == SymbolType.UNKNOWN


def test_currency():
    assert SymbolValidator.currency("AAPL") == "USD"
    assert SymbolValidator.currency("$BTC") == "USD"
    assert SymbolValidator.currency("GGAL.BA") == "ARS"
    assert SymbolValidator.currency("USD.MEP") == "ARS"
