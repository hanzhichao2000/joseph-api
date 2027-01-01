from datetime import date
from unittest.mock import patch

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from joseph_api import (
    AssetType,
    CryptoBaseAsset,
    CryptoInstrument,
    CryptoProduct,
    Currency,
    Exchange,
    Future,
    Instrument,
    InstrumentRegistry,
    Option,
    Stock,
)
from joseph_api.symbol_utils import (
    InternalSymbolMixin,
    format_internal_symbol,
    parse_internal_symbol,
    validate_symbol_contract,
)


def test_future_round_trips():
    f = Future(
        symbol="CFFEX.IF2412",
        exchange_symbol="IF2412",
        product="IF",
        exchange=Exchange.CFFEX,
        asset_type=AssetType.FUTURE,
        multiplier=300.0,
        margin_rate=0.12,
        tick_size=0.2,
        maturity_date=date(2024, 11, 15),
    )
    adapter = TypeAdapter(Future)
    assert adapter.validate_json(adapter.dump_json(f)) == f


def test_option_and_registry():
    o = Option(
        symbol="CFFEX.IO2412-C-4000",
        exchange_symbol="IO2412-C-4000",
        product="IO",
        exchange=Exchange.CFFEX,
        asset_type=AssetType.OPTION,
        underlying_symbol="IF2412",
        strike=4000.0,
        expiry=date(2024, 11, 15),
        multiplier=100.0,
        tick_size=0.2,
        option_type="call",
        margin_rate=0.12,
    )
    assert o.strike == 4000.0 and o.exercise_style == "european"
    assert InstrumentRegistry() is not None


@pytest.mark.parametrize("base", list(CryptoBaseAsset))
@pytest.mark.parametrize("first_product", list(CryptoProduct))
def test_crypto_qualified_lookup_precedes_bare_fallback(base, first_product):
    raw = f"{base}USDT"
    spot = CryptoInstrument.create(
        product=CryptoProduct.SPOT, exchange_symbol=raw, base_asset=base, quote_asset=Currency.USDT
    )
    perpetual = CryptoInstrument.create(
        product=CryptoProduct.LINEAR_PERP,
        exchange_symbol=raw,
        base_asset=base,
        quote_asset=Currency.USDT,
        settlement_asset=Currency.USDT,
    )
    first, second = (spot, perpetual) if first_product == CryptoProduct.SPOT else (perpetual, spot)
    registry = InstrumentRegistry()
    registry.register(first)
    for expected in (first, second):
        with patch.object(registry, "get", wraps=registry.get) as fallback:
            with pytest.raises(ValueError, match="qualified"):
                registry.get_crypto(raw)
            fallback.assert_not_called()
            assert registry.get_crypto(expected.symbol) is expected
            fallback.assert_called_once_with(expected.symbol)
        assert registry.get_or_none(expected.symbol) is expected
        with pytest.raises(ValueError, match="qualified"):
            registry.get(raw)
        if expected is first:
            registry.register(second)

    assert spot.symbol == f"BINANCE.SPOT:{raw}"
    assert perpetual.symbol == f"BINANCE.LINEAR_PERP:{raw}:USDT"
    assert registry.get_crypto(spot.symbol).settlement_asset is None
    assert registry.get_crypto(perpetual.symbol).settlement_asset == Currency.USDT
    for instrument in (spot, perpetual):
        parsed = parse_internal_symbol(instrument.symbol)
        assert validate_symbol_contract(instrument.symbol) == parsed
        assert parsed == (Exchange.BINANCE, instrument.symbol.split(".", 1)[1])
        assert format_internal_symbol(*parsed) == instrument.symbol
        assert CryptoInstrument.model_validate_json(instrument.model_dump_json()) == instrument
        assert registry.get_crypto(instrument.symbol).exchange_symbol == raw

    # The same bare code resolves through the unguarded legacy route.
    legacy_registry = InstrumentRegistry()
    legacy = Stock.create(raw, Exchange.NYSE, asset_type=AssetType.STOCK)
    legacy_registry.register(legacy)
    assert legacy_registry.get(raw) is legacy
    assert legacy_registry.get(f"NYSE.{raw}") is legacy
    assert legacy.currency == Currency.USD


def test_legacy_symbol_mixin_cannot_expose_crypto_suffix_as_venue_code():
    class LegacySymbol(InternalSymbolMixin, BaseModel):
        symbol: str

    legacy = LegacySymbol(symbol="CFFEX.IF2412")
    assert legacy.exchange == Exchange.CFFEX
    assert legacy.exchange_symbol == "IF2412"
    assert legacy.model_dump_json() == '{"symbol":"CFFEX.IF2412"}'
    assert LegacySymbol.model_validate_json(legacy.model_dump_json()) == legacy
    for route in ("BINANCE.SPOT:BTCUSDT", "BINANCE.LINEAR_PERP:BTCUSDT:USDT"):
        with pytest.raises(ValidationError, match=r"InstrumentRegistry.get_crypto"):
            LegacySymbol(symbol=route)
        with pytest.raises(ValueError, match=r"InstrumentRegistry.get_crypto"):
            _ = legacy.model_copy(update={"symbol": route}).exchange_symbol


def test_crypto_construction_and_atomic_registration_reject_conflicts():
    values = {
        "symbol": "BINANCE.SPOT:BTCUSDT",
        "exchange_symbol": "BTCUSDT",
        "exchange": "BINANCE",
        "asset_type": "CRYPTO",
        "product": "SPOT",
        "base_asset": "BTC",
        "quote_asset": "USDT",
    }
    first = CryptoInstrument.model_validate(values)
    second = CryptoInstrument.model_validate(
        values
        | {"symbol": "BINANCE.SPOT:ETHUSDT", "exchange_symbol": "ETHUSDT", "base_asset": "ETH"}
    )
    for changes in (
        {"quote_asset": None},
        {"quote_asset": "USD"},
        {"currency": "USD"},
        {"settlement_asset": "USDT"},
        {"base_asset": "ETH"},
        {"exchange_symbol": "BTCUSDT:"},
        {"exchange_symbol": "BTCUSDT."},
        {"exchange_symbol": ""},
        {"symbol": "BINANCE.BTCUSDT"},
        {"exchange": "UNKNOWN"},
        {"product": "INVERSE"},
        {"undocumented": "field"},
    ):
        with pytest.raises(ValidationError):
            CryptoInstrument.model_validate(values | changes)
    with pytest.raises(ValidationError, match="quote_asset"):
        CryptoInstrument.model_validate({k: v for k, v in values.items() if k != "quote_asset"})
    with pytest.raises(ValidationError, match="settles"):
        CryptoInstrument.model_validate(
            values | {"symbol": "BINANCE.LINEAR_PERP:BTCUSDT:USDT", "product": "LINEAR_PERP"}
        )
    with pytest.raises(ValidationError, match="explicit crypto profile"):
        Instrument.model_validate(values)

    registry = InstrumentRegistry()
    registry.register(first)
    registry.register(first)
    invalid = first.model_copy(update={"base_asset": CryptoBaseAsset.ETH})
    with pytest.raises(ValueError, match="disagrees"):
        registry.register(invalid)
    with pytest.raises(ValueError, match="disagrees"):
        registry.register_many([second, invalid])
    assert registry.list_all() == [first]
    assert registry.get_or_none(second.symbol) is None
    assert registry.get_crypto(first.symbol).currency == Currency.USDT
    registry.register_many([second, first])
    assert registry.get_crypto(second.symbol) is second


@pytest.mark.parametrize("exchange", [Exchange.UNKNOWN, Exchange.NYSE])
def test_explicit_crypto_requires_a_profile_before_defaults_and_registration(exchange):
    legacy = Stock.create("BTCUSDT", exchange, asset_type=AssetType.STOCK)
    values = {
        "symbol": legacy.symbol,
        "exchange_symbol": legacy.exchange_symbol,
        "exchange": exchange,
        "asset_type": AssetType.CRYPTO,
        "product": "SPOT",
    }
    with pytest.raises(ValidationError, match="explicit crypto profile"):
        Instrument.model_validate(values)
    invalid = Instrument.model_construct(**values)
    other = Stock.create("SPY", Exchange.NYSE, asset_type=AssetType.STOCK)
    registry = InstrumentRegistry()
    with pytest.raises(ValueError, match="explicit crypto profile"):
        registry.register(invalid)
    with pytest.raises(KeyError):
        registry.get("BTCUSDT")
    registry.register(legacy)
    with pytest.raises(ValueError, match="explicit crypto profile"):
        registry.register(invalid)
    with pytest.raises(ValueError, match="explicit crypto profile"):
        registry.register_many([other, invalid])
    assert registry.list_all() == [legacy]
    assert registry.get("BTCUSDT") is legacy
    assert registry.get(legacy.symbol) is legacy
    assert registry.get_or_none(other.symbol) is None
    registry.register_many([other])
    assert registry.get("SPY") is other


def test_lookup_rejects_legacy_instance_mutated_to_crypto():
    legacy = Stock.create("BTCUSDT", Exchange.NYSE, asset_type=AssetType.STOCK)
    registry = InstrumentRegistry()
    registry.register(legacy)
    assert registry.get("BTCUSDT") is legacy
    assert registry.get(legacy.symbol) is legacy
    assert registry.get_or_none(legacy.symbol) is legacy
    legacy.asset_type = AssetType.CRYPTO
    with pytest.raises(ValueError, match="product-qualified"):
        registry.get("BTCUSDT")
    with pytest.raises(ValueError, match="explicit crypto profile"):
        registry.get(legacy.symbol)
    assert registry.get_or_none(legacy.symbol) is None


@pytest.mark.parametrize(
    "changes", [{"exchange": "BINANCE"}, {"asset_type": "CRYPTO"}, {"product": "SPOT"}]
)
def test_crypto_registration_rejects_copies_that_require_type_conversion(changes):
    spot = CryptoInstrument.create(
        product=CryptoProduct.SPOT,
        exchange_symbol="BTCUSDT",
        base_asset=CryptoBaseAsset.BTC,
        quote_asset=Currency.USDT,
    )
    stock = Stock.create("SPY", Exchange.NYSE, asset_type=AssetType.STOCK)
    bad = spot.model_copy(update=changes)
    registry = InstrumentRegistry()
    with pytest.raises((TypeError, ValueError), match="Exchange|validated types"):
        registry.register(bad)
    with pytest.raises((TypeError, ValueError), match="Exchange|validated types"):
        registry.register_many([stock, bad])
    assert not registry.list_all()
    assert registry.list_by_exchange(Exchange.BINANCE) == []

    registry.register_many([stock, spot])
    assert registry.get_crypto(spot.symbol) is spot
    assert registry.get(stock.symbol) is stock
    assert registry.list_by_exchange("BINANCE") == [spot]
    assert registry.list_by_exchange(Exchange.NYSE) == [stock]
