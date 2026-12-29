import math
from datetime import date, datetime

import pytest
from pydantic import ValidationError

from joseph_api import Bar, Exchange, Fee, Margin, Settlement, Tick
from joseph_api.enums import EXCHANGE_DEFAULT_CURRENCY, Currency
from joseph_api.market import _require_finite_or_nan
from joseph_api.symbol_utils import parse_internal_symbol


def test_bar_missing_volume_is_nan():
    bar = Bar(
        symbol="IF2412",
        exchange=Exchange.CFFEX,
        start=datetime(2024, 1, 2, 9, 30),
        end=datetime(2024, 1, 2, 9, 35),
        open=1.0,
        high=2.0,
        low=0.5,
        close=1.5,
    )
    assert math.isnan(bar.volume) and math.isnan(bar.open_interest)
    assert math.isnan(bar.adj_close)
    assert bar.extra == {}


def test_bar_adjusted_close_and_extension_are_independent():
    base = {
        "symbol": "IF2412",
        "exchange": Exchange.CFFEX,
        "start": datetime(2024, 1, 2, 9, 30),
        "end": datetime(2024, 1, 2, 9, 35),
        "open": 1.0,
        "high": 2.0,
        "low": 0.5,
        "close": 1.5,
    }
    bar = Bar(**base, adj_close=1.25, open_interest=0, extra={"settle": 1.4})
    assert (bar.close, bar.adj_close, bar.open_interest) == (1.5, 1.25, 0)
    assert bar.extra == {"settle": 1.4}
    missing = Bar(**base, adj_close=None, open_interest=None)
    assert math.isnan(missing.adj_close) and math.isnan(missing.open_interest)
    assert missing.extra == {}
    with pytest.raises(ValidationError):
        Bar(**base, extra='{"settle": 1.4}')


def test_nyse_arca_has_distinct_identity_and_usd():
    assert parse_internal_symbol("NYSE_ARCA.SPY") == (Exchange.NYSE_ARCA, "SPY")
    assert EXCHANGE_DEFAULT_CURRENCY[Exchange.NYSE_ARCA] == Currency.USD


def test_account_dtos_carry_provenance():
    s = Settlement(symbol="IF2412", trade_date=date(2024, 1, 2), settlement_price=1.5)
    m = Margin(
        symbol="IF2412", trade_date=date(2024, 1, 2), margin_rate_long=0.12, margin_rate_short=0.12
    )
    fee = Fee(
        symbol="IF2412",
        trade_date=date(2024, 1, 2),
        fee_open=0.3e-4,
        fee_close=0.3e-4,
        fee_close_today=3.45e-4,
    )
    assert (s.settlement_price, m.provenance, fee.fee_unit) == (1.5, "declared", "per_lot")


def test_tick_nan_sides():
    t = Tick(symbol="IF2412", exchange=Exchange.CFFEX, ts=datetime(2024, 1, 2, 9, 30), last=1.0)
    assert math.isnan(t.bid) and math.isnan(t.ask)


def test_bar_none_numeric_is_nan():
    bar = Bar(
        symbol="IF2412",
        exchange=Exchange.CFFEX,
        start=datetime(2024, 1, 2, 9, 30),
        end=datetime(2024, 1, 2, 9, 35),
        open=1.0,
        high=2.0,
        low=0.5,
        close=1.5,
        volume=None,
    )
    assert math.isnan(bar.volume)


def test_numeric_helper_preserves_nan_identity():
    value = float("nan")
    assert _require_finite_or_nan(value) is value


@pytest.mark.parametrize(
    "value, expected", [("1.25", 1.25), ("inf", math.inf), ("-inf", -math.inf)]
)
def test_numeric_helper_converts_other_inputs_with_float(value, expected):
    assert _require_finite_or_nan(value) == expected


def test_numeric_helper_rejects_non_numeric():
    with pytest.raises(TypeError):
        _require_finite_or_nan(object())


def test_tick_rejects_none_last():
    with pytest.raises(ValidationError):
        Tick(symbol="IF2412", exchange=Exchange.CFFEX, ts=datetime(2024, 1, 2, 9, 30), last=None)


def test_intraday_fees_are_distinct_and_optional():
    from joseph_api.cost import CostConfig
    from joseph_api.field_alias import DataFieldAlias

    fee = Fee(
        symbol="IF2412", trade_date=date(2024, 1, 2), fee_open=1, fee_close=2, fee_close_today=3
    )
    for model in (fee, CostConfig()):
        assert model.intraday_open_rate is None and model.intraday_open_fixed_per_lot is None
        data = model.model_dump()
        data[DataFieldAlias.COMMISSION_INTRADAY_OPEN_RATE] = 0.00004
        data[DataFieldAlias.COMMISSION_INTRADAY_OPEN_FIXED_PER_LOT] = 0
        new = type(model).model_validate(data)
        assert new.intraday_open_rate == 0.00004 and new.intraday_open_fixed_per_lot == 0
        with pytest.raises(ValidationError):
            type(model).model_validate(data | {"intraday_open_rate": 1.1})
