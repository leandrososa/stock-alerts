from dataclasses import dataclass
from enum import Enum
from typing import Optional
import re


class SymbolType(Enum):
    US_STOCK = "us_stock"
    ARGENTINA_STOCK = "argentina_stock"
    CRYPTO = "crypto"
    DOLLAR = "dollar"
    UNKNOWN = "unknown"


@dataclass
class SymbolInfo:
    symbol: str
    display_name: str
    symbol_type: SymbolType
    normalized_symbol: str
    coingecko_id: Optional[str] = None


# Argentine dollar rates: symbol name -> (dolarapi.com "casa", display name)
DOLLAR_RATES = {
    "OFICIAL": ("oficial", "Dólar Oficial"),
    "BLUE": ("blue", "Dólar Blue"),
    "MEP": ("bolsa", "Dólar MEP"),
    "CCL": ("contadoconliqui", "Dólar CCL"),
    "MAYORISTA": ("mayorista", "Dólar Mayorista"),
    "CRIPTO": ("cripto", "Dólar Cripto"),
    "TARJETA": ("tarjeta", "Dólar Tarjeta"),
}
DOLLAR_PREFIX = "USD."


US_TICKER = re.compile(r"^[A-Z]{1,5}$")


class SymbolValidator:
    ARGENTINA_SUFFIX = ".BA"
    CRYPTO_PREFIXES = {"$", "¢"}

    COMMON_CRYPTO_IDS = {
        "btc": "bitcoin",
        "bitcoin": "bitcoin",
        "eth": "ethereum",
        "ethereum": "ethereum",
        "xrp": "ripple",
        "ripple": "ripple",
        "ada": "cardano",
        "cardano": "cardano",
        "sol": "solana",
        "solana": "solana",
        "doge": "dogecoin",
        "dogecoin": "dogecoin",
        "dot": "polkadot",
        "polkadot": "polkadot",
        "matic": "matic-network",
        "avax": "avalanche-2",
        "avalanche": "avalanche-2",
        "link": "chainlink",
        "chainlink": "chainlink",
        "ltc": "litecoin",
        "litecoin": "litecoin",
        "bnb": "binancecoin",
        "usdt": "tether",
        "tether": "tether",
        "usdc": "usd-coin",
        "shib": "shiba-inu",
        "shiba": "shiba-inu",
        "uni": "uniswap",
        "uniswap": "uniswap",
        "atom": "cosmos",
        "cosmos": "cosmos",
        "xlm": "stellar",
        "stellar": "stellar",
        "algo": "algorand",
        "algorand": "algorand",
        "vet": "vechain",
        "vechain": "vechain",
        "fil": "filecoin",
        "filecoin": "filecoin",
        "near": "near",
        "ftm": "fantom",
        "fantom": "fantom",
        "sand": "the-sandbox",
        "mana": "decentraland",
        "aave": "aave",
        "apt": "aptos",
        "aptos": "aptos",
        "arb": "arbitrum",
        "arbitrum": "arbitrum",
        "op": "optimism",
        "optimism": "optimism",
        "pepe": "pepe",
        "wld": "worldcoin-wld",
        "worldcoin": "worldcoin-wld",
        "render": "render-token",
        "rndr": "render-token",
        "grt": "the-graph",
        "inj": "injective-protocol",
        "sui": "sui",
        "sei": "sei-network",
        "ton": "the-open-network",
        "toncoin": "the-open-network",
        "kas": "kaspa",
        "hbar": "hedera-hashgraph",
        "hedera": "hedera-hashgraph",
        "kaspa": "kaspa",
        "fet": "fetch-ai",
        "ocean": "ocean-protocol",
        "agix": "singularitynet",
        "imx": "immutable-x",
        "enj": "enjincoin",
        "gmt": "stepn",
        "ape": "apecoin",
        "crv": "curve-dao-token",
        "ldo": "lido-dao",
        "maker": "maker",
        "mkr": "maker",
        "snx": "havven",
        "1inch": "1inch",
        "comp": "compound-governance-token",
        "compound": "compound-governance-token",
        "sushi": "sushi",
        "yfi": "yearn-finance",
    }

    @classmethod
    def identify(cls, symbol: str) -> SymbolInfo:
        symbol = symbol.strip().upper()
        original = symbol

        # USD.MEP, DOLAR.MEP, USD/MEP... A prefix is required because names
        # like CCL are also US tickers.
        dollar = re.match(r"^(?:USD|DOLAR)[./](\w+)$", symbol)
        if dollar and dollar.group(1) in DOLLAR_RATES:
            name = dollar.group(1)
            return SymbolInfo(
                symbol=original,
                display_name=DOLLAR_RATES[name][1],
                symbol_type=SymbolType.DOLLAR,
                normalized_symbol=DOLLAR_PREFIX + name,
            )

        if symbol.endswith(cls.ARGENTINA_SUFFIX):
            return SymbolInfo(
                symbol=original,
                display_name=symbol,
                symbol_type=SymbolType.ARGENTINA_STOCK,
                normalized_symbol=symbol,
            )

        # Without the $ prefix, a ticker of up to 5 letters is a US stock even
        # if a coin has the same ticker: LTC is LTC Properties and BTC the
        # Grayscale Bitcoin Mini Trust. Longer coin names (BITCOIN) work bare.
        crypto_check = symbol.lstrip("$¢").lower()
        if symbol.startswith(("$", "¢")) or (
            crypto_check in cls.COMMON_CRYPTO_IDS and not US_TICKER.match(symbol)
        ):
            coingecko_id = cls.COMMON_CRYPTO_IDS.get(crypto_check, crypto_check)
            return SymbolInfo(
                symbol=original.lstrip("$¢"),
                display_name=f"${symbol.lstrip('$¢')}",
                symbol_type=SymbolType.CRYPTO,
                normalized_symbol=symbol.lstrip("$¢"),
                coingecko_id=coingecko_id,
            )

        if US_TICKER.match(symbol):
            return SymbolInfo(
                symbol=original,
                display_name=symbol,
                symbol_type=SymbolType.US_STOCK,
                normalized_symbol=symbol,
            )

        return SymbolInfo(
            symbol=original,
            display_name=symbol,
            symbol_type=SymbolType.UNKNOWN,
            normalized_symbol=symbol,
        )

    @classmethod
    def is_crypto(cls, symbol: str) -> bool:
        return cls.identify(symbol).symbol_type == SymbolType.CRYPTO

    @classmethod
    def currency(cls, symbol: str) -> str:
        """Currency the asset is quoted in."""
        kind = cls.identify(symbol).symbol_type
        return "ARS" if kind in (SymbolType.ARGENTINA_STOCK, SymbolType.DOLLAR) else "USD"

    @classmethod
    def is_argentina(cls, symbol: str) -> bool:
        return cls.identify(symbol).symbol_type == SymbolType.ARGENTINA_STOCK

    @classmethod
    def get_coingecko_id(cls, symbol: str) -> Optional[str]:
        info = cls.identify(symbol)
        return info.coingecko_id
