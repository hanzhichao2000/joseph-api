"""Enumerations for the frozen monolith trading platform."""

from enum import StrEnum


class Exchange(StrEnum):
    """Exchange enumeration.

    Values identify the exchange or venue in an internal symbol.
    """

    UNKNOWN = "UNKNOWN"  # Unknown or unspecified exchange
    CFFEX = "CFFEX"  # China Financial Futures Exchange
    SHFE = "SHFE"  # Shanghai Futures Exchange
    DCE = "DCE"  # Dalian Commodity Exchange
    CZCE = "CZCE"  # Zhengzhou Commodity Exchange
    INE = "INE"  # Shanghai International Energy Exchange
    GFEX = "GFEX"  # Guangzhou Futures Exchange
    SSE = "SSE"  # Shanghai Stock Exchange
    SZSE = "SZSE"  # Shenzhen Stock Exchange
    HKEX = "HKEX"  # Hong Kong Exchanges and Clearing
    NYSE = "NYSE"  # New York Stock Exchange
    NYSE_ARCA = "NYSE_ARCA"  # NYSE Arca exchange
    NASDAQ = "NASDAQ"  # NASDAQ Stock Market
    BINANCE = "BINANCE"


class AssetType(StrEnum):
    """Asset type enumeration."""

    FUTURE = "FUTURE"
    STOCK = "STOCK"
    OPTION = "OPTION"
    CRYPTO = "CRYPTO"
    BOND = "BOND"
    ETF = "ETF"
    COMMODITY = "COMMODITY"


class Currency(StrEnum):
    """Currency enumeration for instrument denomination."""

    CNY = "CNY"  # Chinese Yuan
    USD = "USD"  # US Dollar
    HKD = "HKD"  # Hong Kong Dollar
    EUR = "EUR"  # Euro
    JPY = "JPY"  # Japanese Yen
    GBP = "GBP"  # British Pound
    USDT = "USDT"


class CryptoProduct(StrEnum):
    """Supported crypto market products."""

    SPOT = "SPOT"
    LINEAR_PERP = "LINEAR_PERP"


class CryptoBaseAsset(StrEnum):
    """Base assets of the supported crypto instruments."""

    BTC = "BTC"
    ETH = "ETH"


# Default currency mapping by exchange
EXCHANGE_DEFAULT_CURRENCY: dict["Exchange", Currency] = {
    Exchange.CFFEX: Currency.CNY,
    Exchange.SHFE: Currency.CNY,
    Exchange.DCE: Currency.CNY,
    Exchange.CZCE: Currency.CNY,
    Exchange.INE: Currency.CNY,
    Exchange.SSE: Currency.CNY,
    Exchange.SZSE: Currency.CNY,
    Exchange.HKEX: Currency.HKD,
    Exchange.NYSE: Currency.USD,
    Exchange.NYSE_ARCA: Currency.USD,
    Exchange.NASDAQ: Currency.USD,
}
