import json
import math
from collections import deque
from datetime import UTC, date, datetime
from itertools import permutations

import pytest
from pydantic import ValidationError

from joseph_api import (
    ArchiveLocator,
    Bar,
    CandleFieldClock,
    CryptoBaseAsset,
    CryptoInstrument,
    CryptoProduct,
    CryptoTradeExecution,
    CryptoTradeProjection,
    EpochTimestamp,
    Exchange,
    Fee,
    Margin,
    ObservationClocks,
    PerpetualPriceCandle,
    PerpetualPriceRole,
    PublishedFundingRate,
    RawCryptoTrade,
    RestLocator,
    RevisionFile,
    RevisionRecord,
    Settlement,
    SourceEvidence,
    SourceInterval,
    SourceRevisionPin,
    SpotCandleUpdate,
    SpotClosedMinute,
    StreamLocator,
    Tick,
    TradeAggressor,
    TradeConflictReason,
    TradeDelivery,
    UtcWindow,
    project_crypto_trades,
)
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


_CRYPTO_MIDNIGHT_US = 1_735_689_600_000_000


def _at_us(offset=0):
    return EpochTimestamp(value=_CRYPTO_MIDNIGHT_US + offset, unit="us")


def _at_ms(offset=0):
    return EpochTimestamp(value=_CRYPTO_MIDNIGHT_US // 1000 + offset, unit="ms")


def _crypto_instrument(product=CryptoProduct.SPOT, base=CryptoBaseAsset.BTC):
    return CryptoInstrument.create(
        product=product,
        exchange_symbol=f"{base}USDT",
        base_asset=base,
        quote_asset=Currency.USDT,
        settlement_asset=Currency.USDT if product == CryptoProduct.LINEAR_PERP else None,
    )


def _archive(dataset="trades", revision="v1", *, revision_known=None, digest="a" * 64):
    return SourceEvidence(
        source="synthetic",
        dataset=dataset,
        locator=ArchiveLocator(partition="2025-01-01", file_sha256=digest, row=5),
        source_revision=revision,
        revision_first_known=revision_known,
    )


def _rest(request_id="page"):
    return SourceEvidence(
        source="synthetic", dataset="trades", locator=RestLocator(request_id=request_id, row=0)
    )


_DEFAULT_TRADE_KNOWN = _at_ms(1000)


def _delivery(
    trade_id, position, *, session="A", source=None, known=_DEFAULT_TRADE_KNOWN, **fields
):
    trade = RawCryptoTrade(
        **(
            {
                "trade_id": str(trade_id),
                "instrument": _crypto_instrument(),
                "trade_time": _at_us(15_000),
                "price": "99.00",
                "base_quantity": "0.00003000",
            }
            | fields
        )
    )
    return TradeDelivery(
        trade=trade,
        source=source
        or SourceEvidence(
            source="synthetic",
            dataset="trades",
            locator=StreamLocator(session_id=session, position=position),
        ),
        clocks=ObservationClocks(first_known=known),
        trade_time_first_known=_DEFAULT_TRADE_KNOWN,
        price_first_known=_DEFAULT_TRADE_KNOWN,
        base_quantity_first_known=_DEFAULT_TRADE_KNOWN,
    )


def test_crypto_source_evidence_roundtrip_preserves_locators_and_publication():
    archive = _archive()
    publication = RevisionRecord(
        capability_id="executions",
        schema_version="1",
        source="normalized",
        revision_id="published",
        content_digest="b" * 64,
        files=(),
    )
    bound = SourceEvidence.model_validate(archive.model_dump() | {"publication": publication})
    assert bound.source_revision == "v1"
    assert bound.locator.file_sha256 == "a" * 64
    assert bound.publication == publication
    assert not bound.is_visible_at(_at_ms(10_000))
    for evidence in (archive, bound, _rest(), _delivery("trade/A", 5).source):
        wire = evidence.model_dump_json()
        assert SourceEvidence.model_validate_json(wire).model_dump_json() == wire
        with pytest.raises(ValidationError):
            SourceEvidence.model_validate(evidence.model_dump() | {"unlisted": "value"})
    for changes in ({"file_sha256": "not-a-digest"}, {"partition": " "}, {"row": True}):
        with pytest.raises(ValidationError):
            SourceEvidence.model_validate(
                archive.model_dump() | {"locator": archive.locator.model_dump() | changes}
            )
    with pytest.raises(ValidationError, match="source revision"):
        SourceEvidence.model_validate(archive.model_dump() | {"source_revision": None})
    with pytest.raises(ValidationError):
        RestLocator.model_validate({"request_id": "", "row": 0})
    with pytest.raises(ValidationError):
        StreamLocator.model_validate({"session_id": "live", "position": -1})
    unknown = _delivery("trade/A", 5, known=None, source=archive)
    assert unknown.source.publication is None
    assert not project_crypto_trades(
        [unknown],
        cutoff=_at_ms(5000),
        pin=SourceRevisionPin(source=archive.source, dataset=archive.dataset, revision="v1"),
    ).executions


def test_crypto_epoch_clocks_preserve_utc_transition_and_inclusive_close():
    previous = UtcWindow(start=_at_ms(-86_400_000), end=_at_ms(-1), end_inclusive=True)
    current = UtcWindow(start=_at_us(), end=_at_us(59_999_999), end_inclusive=True)
    current_ms = UtcWindow(start=_at_ms(), end=_at_ms(59_999), end_inclusive=True)
    assert _at_us().microseconds == _at_ms().microseconds
    assert _at_us().to_datetime() == datetime(2025, 1, 1, tzinfo=UTC)
    assert _at_us(-1).to_datetime() == datetime(2024, 12, 31, 23, 59, 59, 999999, tzinfo=UTC)
    assert previous.end_microseconds == current.start.microseconds
    assert previous.contains(_at_us(-1)) and not previous.contains(_at_us())
    assert not current.contains(_at_us(-1)) and current.contains(_at_us())
    assert current.end_microseconds == current_ms.end_microseconds == _at_ms(60_000).microseconds
    assert current.end.unit == "us" and current_ms.end.unit == "ms"
    assert not current.contains(_at_ms(60_000))
    for invalid in (
        {"value": 1735689600000},
        {"value": 1, "unit": "s"},
        {"value": "1", "unit": "ms"},
        {"value": 1.0, "unit": "ms"},
        {"value": True, "unit": "ms"},
        {"value": 2**63 // 1000 + 1, "unit": "ms"},
        {"value": -(2**63) - 1, "unit": "us"},
    ):
        with pytest.raises(ValidationError):
            EpochTimestamp.model_validate(invalid)
    largest = EpochTimestamp(value=(2**63) - 1, unit="us")
    with pytest.raises(OverflowError):
        largest.exclusive_end_microseconds()
    with pytest.raises(ValidationError, match="exclusive close"):
        UtcWindow(start=_at_us(), end=largest, end_inclusive=True)


def test_crypto_trade_four_clocks_roundtrip_and_only_known_authorizes_visibility():
    delivery = _delivery("trade/A", 0, trade_time=_at_ms(15))
    clocks = ObservationClocks(
        venue_event=_at_ms(100), receipt=_at_ms(1000), first_known=_at_ms(2000)
    )
    delivery = TradeDelivery.model_validate(delivery.model_dump() | {"clocks": clocks})
    wire = delivery.model_dump_json()
    recovered = TradeDelivery.model_validate_json(wire)
    assert recovered == delivery
    assert recovered.model_dump_json() == wire
    assert recovered.trade.trade_time == _at_ms(15)
    assert [
        clock.microseconds - _CRYPTO_MIDNIGHT_US
        for clock in (
            recovered.trade.trade_time,
            clocks.venue_event,
            clocks.receipt,
            clocks.first_known,
        )
    ] == [15_000, 100_000, 1_000_000, 2_000_000]
    assert recovered.visible_trade_at(_at_ms(1500)) is None
    assert recovered.visible_trade_at(_at_ms(2000)) == recovered.trade
    unavailable = recovered.model_copy(
        update={"clocks": clocks.model_copy(update={"first_known": None})}
    )
    assert unavailable.visible_trade_at(_at_ms(9000)) is None
    assert unavailable.trade.key == ("BINANCE.SPOT:BTCUSDT", "trade/A")
    with pytest.raises(ValidationError):
        RawCryptoTrade.model_validate(recovered.trade.model_dump() | {"aggregate_id": "trade/A"})
    with pytest.raises(ValidationError):
        RawCryptoTrade.model_validate(recovered.trade.model_dump() | {"kind": "aggregate_trade"})
    with pytest.raises(ValidationError):
        recovered.trade.price = "100"


def test_crypto_trade_reconnect_rest_overlap_and_product_isolation():
    first = [_delivery(id_, p) for p, id_ in enumerate((100, 101, 102))]
    second = [_delivery(id_, p, session="B") for p, id_ in enumerate((101, 102, 103))]
    cutoff = _at_ms(4000)
    unversioned = project_crypto_trades(first + second, cutoff=cutoff)
    assert [item.trade.trade_id for item in unversioned.executions] == ["100", "101", "102", "103"]
    assert sum(len(item.deliveries) for item in unversioned.executions) == 6
    assert not unversioned.conflicts
    assert all(d.source.source_revision is None for d in first + second)

    rest = _delivery(
        101, 0, source=_rest(), trade_time=_at_ms(15), price="99", base_quantity="0.00003"
    )
    wrong_price = _delivery(101, 0, source=_rest("changed"), price="100")
    wrong_size = _delivery(101, 0, source=_rest("changed-size"), base_quantity="0.00004")
    perpetual = _delivery(101, 0, instrument=_crypto_instrument(CryptoProduct.LINEAR_PERP))
    result = project_crypto_trades(
        first + second + [rest, wrong_price, wrong_size, perpetual], cutoff=cutoff
    )
    assert len(result.executions) == 5
    assert result.executions[1].trade.price == "99.00"
    assert result.executions[1].deliveries == (first[1], second[0], rest)
    assert result.executions[-1].deliveries == (perpetual,)
    assert [conflict.delivery for conflict in result.conflicts] == [wrong_price, wrong_size]
    assert [conflict.fields for conflict in result.conflicts] == [
        (TradeConflictReason.PRICE,),
        (TradeConflictReason.BASE_QUANTITY,),
    ]
    assert type(result).model_validate_json(result.model_dump_json()) == result


def test_crypto_trade_comparison_checks_every_precise_clock_around_coarse_duplicate():
    coarse = _delivery(101, 0, source=_rest(), trade_time=_at_ms(15))
    precise_a = _delivery(101, 1, trade_time=_at_us(15_001))
    precise_b = _delivery(101, 2, trade_time=_at_us(15_999))
    for order in permutations((coarse, precise_a, precise_b)):
        view = project_crypto_trades(order, cutoff=_at_ms(2000))
        assert len(view.executions) == len(view.conflicts) == 1
        kept = view.executions[0]
        first_precise = next(item for item in order if item.trade.trade_time.unit == "us")
        other_precise = next(item for item in order if item not in (first_precise, coarse))
        assert kept.trade.trade_time == first_precise.trade.trade_time
        assert {item.source.locator.kind for item in kept.deliveries} == {"rest", "stream"}
        assert view.conflicts[0].delivery == other_precise
        assert view.conflicts[0].fields == (TradeConflictReason.TRADE_TIME,)
        assert CryptoTradeExecution.model_validate_json(kept.model_dump_json()) == kept
        assert CryptoTradeProjection.model_validate_json(view.model_dump_json()) == view


def test_crypto_trade_view_filters_fields_and_delivery_before_comparison():
    initial = _delivery(101, 0)
    rest = _delivery(
        101, 0, source=_rest(), aggressor=TradeAggressor.BUY, quote_quantity="0.00297000"
    ).model_copy(
        update={"aggressor_first_known": _at_ms(3000), "quote_quantity_first_known": _at_ms(3000)}
    )
    late_trade = _delivery(
        101,
        0,
        source=_rest("late"),
        known=_at_ms(4000),
        price="100",
    )
    late_required = _delivery(101, 1, price="101").model_copy(
        update={"price_first_known": _at_ms(5000)}
    )
    never = _delivery(101, 0, source=_rest("unknown"), known=None, price="102")
    conflicting_fields = _delivery(
        101, 2, aggressor=TradeAggressor.SELL, quote_quantity="0.005"
    ).model_copy(
        update={"aggressor_first_known": _at_ms(5000), "quote_quantity_first_known": _at_ms(5000)}
    )
    for cutoff, aggressor, quote, conflicts in (
        (2000, TradeAggressor.UNKNOWN, None, []),
        (3000, TradeAggressor.BUY, "0.00297000", []),
        (4000, TradeAggressor.BUY, "0.00297000", [late_trade]),
        (5000, TradeAggressor.BUY, "0.00297000", [late_trade, late_required, conflicting_fields]),
    ):
        result = project_crypto_trades(
            [initial, rest, late_trade, never, late_required, conflicting_fields],
            cutoff=_at_ms(cutoff),
        )
        (execution,) = result.executions
        assert execution.trade.aggressor is aggressor
        assert execution.trade.quote_quantity == quote
        assert execution.trade.price == initial.trade.price
        assert execution.deliveries[:2] == (initial, rest)
        assert [conflict.delivery for conflict in result.conflicts] == conflicts
        if cutoff == 5000:
            assert result.conflicts[-1].fields == (
                TradeConflictReason.QUOTE_QUANTITY,
                TradeConflictReason.AGGRESSOR,
            )
    assert rest.trade.aggressor is TradeAggressor.BUY


@pytest.mark.parametrize(
    "field", ("trade_time_first_known", "price_first_known", "base_quantity_first_known")
)
def test_crypto_trade_requires_each_field_clock_before_projection_and_comparison(field):
    original = _delivery(101, 0)
    candidate = _delivery(101, 0, source=_rest())
    evidence = candidate.model_dump()
    evidence.pop(field)
    cutoff, late = _at_ms(2000), _at_ms(5000)

    for payload in (evidence, evidence | {field: None}, evidence | {field: late}):
        withheld = TradeDelivery.model_validate_json(
            TradeDelivery.model_validate(payload).model_dump_json()
        )
        assert withheld.trade == candidate.trade
        assert withheld.visible_trade_at(cutoff) is None
        assert not project_crypto_trades([withheld], cutoff=cutoff).executions
        view = project_crypto_trades([original, withheld], cutoff=cutoff)
        (execution,) = view.executions
        assert execution.trade == original.trade
        assert execution.deliveries == (original, withheld)
        assert not view.conflicts
        if payload.get(field) is None:
            assert not project_crypto_trades([withheld], cutoff=late).executions
        else:
            (complete,) = project_crypto_trades([withheld], cutoff=late).executions
            assert complete.trade == candidate.trade


@pytest.mark.parametrize("reverse", (False, True))
def test_crypto_trade_visible_quantity_conflicts_while_price_is_delayed(reverse):
    original = _delivery(101, 0)
    corrected = _delivery(101, 0, source=_rest(), price="100", base_quantity="0.00004000")
    corrected = TradeDelivery.model_validate(
        corrected.model_dump() | {"price_first_known": _at_ms(5000)}
    )
    deliveries = [corrected, original] if reverse else [original, corrected]

    early = project_crypto_trades(deliveries, cutoff=_at_ms(3000))
    (conflict,) = early.conflicts
    assert conflict.delivery == deliveries[1]
    assert conflict.fields == (TradeConflictReason.BASE_QUANTITY,)
    if reverse:
        assert not early.executions
    else:
        (execution,) = early.executions
        assert execution.trade == original.trade
        assert execution.deliveries == (original,)
    assert CryptoTradeProjection.model_validate_json(early.model_dump_json()) == early
    assert not project_crypto_trades([corrected], cutoff=_at_ms(3000)).executions

    late = project_crypto_trades(deliveries, cutoff=_at_ms(5000))
    (execution,) = late.executions
    (conflict,) = late.conflicts
    assert execution.deliveries == (deliveries[0],)
    assert conflict.delivery == deliveries[1]
    assert conflict.fields == (TradeConflictReason.PRICE, TradeConflictReason.BASE_QUANTITY)


def test_crypto_trade_merges_compatible_visible_fields_before_counting():
    partial_price = _delivery(101, 0).model_copy(update={"price_first_known": None})
    partial_quantity = _delivery(101, 1, base_quantity="0.00004").model_copy(
        update={"trade_time_first_known": None}
    )
    compatible = partial_quantity.model_copy(update={"trade": partial_price.trade})
    cutoff = _at_ms(3000)
    another = _delivery(102, 2)
    view = project_crypto_trades([partial_price, another, compatible], cutoff=cutoff)
    merged, ordered_second = view.executions
    assert merged.trade == partial_price.trade
    assert merged.deliveries == (partial_price, compatible)
    assert ordered_second.trade == another.trade
    assert not view.conflicts
    assert CryptoTradeExecution.model_validate_json(merged.model_dump_json()) == merged
    assert CryptoTradeProjection.model_validate_json(view.model_dump_json()) == view
    view = project_crypto_trades([partial_price, partial_quantity], cutoff=cutoff)
    assert not view.executions
    (conflict,) = view.conflicts
    assert conflict.fields == (TradeConflictReason.BASE_QUANTITY,)


def test_crypto_trade_projection_rejects_duplicate_or_unsupported_executions():
    delivery = _delivery(101, 0)
    view = project_crypto_trades([delivery], cutoff=_at_ms(3000))
    (execution,) = view.executions
    wire = view.model_dump(mode="json")
    (wire_execution,) = wire["executions"]
    assert CryptoTradeProjection.model_validate_json(view.model_dump_json()) == view

    with pytest.raises(ValidationError, match="keys must be unique"):
        CryptoTradeProjection(
            cutoff=view.cutoff,
            deliveries=(delivery,),
            executions=(execution, execution),
            conflicts=(),
        )
    with pytest.raises(ValidationError, match="keys must be unique"):
        CryptoTradeProjection.model_validate_json(
            json.dumps(wire | {"executions": [wire_execution, wire_execution]})
        )

    for deliveries, error in (
        ((), "at least one delivery"),
        ((_delivery(102, 0),), "delivery key must match"),
        (
            (_delivery(101, 0, instrument=_crypto_instrument(CryptoProduct.LINEAR_PERP)),),
            "delivery key must match",
        ),
    ):
        with pytest.raises(ValidationError, match=error):
            CryptoTradeExecution(trade=execution.trade, deliveries=deliveries, cutoff=view.cutoff)
        with pytest.raises(ValidationError, match=error):
            CryptoTradeProjection.model_validate_json(
                json.dumps(
                    wire
                    | {
                        "executions": [
                            wire_execution
                            | {"deliveries": [item.model_dump(mode="json") for item in deliveries]}
                        ]
                    }
                )
            )


def test_crypto_trade_earlier_partial_price_anchors_later_complete_evidence():
    partial = _delivery(101, 0, price="100.00").model_copy(
        update={"base_quantity_first_known": None}
    )
    complete = _delivery(101, 1, price="99", known=_at_ms(2000))
    before = project_crypto_trades([partial, complete], cutoff=_at_ms(1999))
    assert not before.executions and not before.conflicts

    cutoff = _at_ms(2000)
    view = project_crypto_trades([partial, complete], cutoff=cutoff)
    assert not view.executions
    (conflict,) = view.conflicts
    assert conflict.delivery == complete
    assert conflict.fields == (TradeConflictReason.PRICE,)
    assert CryptoTradeProjection.model_validate_json(view.model_dump_json()) == view

    reverse = project_crypto_trades([complete, partial], cutoff=cutoff)
    (execution,) = reverse.executions
    assert execution.trade.price == "99"
    assert execution.deliveries == (complete,)
    (conflict,) = reverse.conflicts
    assert conflict.delivery == partial
    assert conflict.fields == (TradeConflictReason.PRICE,)
    assert CryptoTradeProjection.model_validate_json(reverse.model_dump_json()) == reverse

    compatible = _delivery(101, 1, price="100", known=_at_ms(2000))
    assembled = project_crypto_trades([partial, compatible], cutoff=cutoff)
    (execution,) = assembled.executions
    assert execution.trade.price == "100.00"
    assert execution.deliveries == (partial, compatible)
    assert not assembled.conflicts
    assert CryptoTradeExecution.model_validate_json(execution.model_dump_json()) == execution


def test_crypto_trade_late_complete_price_does_not_replace_compatible_earlier_partials():
    position_0 = _delivery(101, 0).model_copy(update={"price_first_known": None})
    position_1 = _delivery(101, 1).model_copy(update={"trade_time_first_known": None})
    position_2 = _delivery(101, 2, known=_at_ms(4000), price="100").model_copy(
        update={"price_first_known": _at_ms(4000)}
    )
    deliveries = (position_0, position_1, position_2)
    early = project_crypto_trades(iter(deliveries), cutoff=_at_ms(3000))
    late = project_crypto_trades(iter(deliveries), cutoff=_at_ms(4000))

    for result in (early, late):
        assert result.deliveries == deliveries
        (execution,) = result.executions
        assert execution.trade.price == "99.00"
        assert execution.deliveries == (position_0, position_1)
        rollup = result.model_dump(mode="json")
        assert CryptoTradeProjection.model_validate_json(json.dumps(rollup)) == result
        rollup["executions"][0]["trade"]["price"] = "999"
        with pytest.raises(ValidationError, match="match the replay"):
            CryptoTradeProjection.model_validate_json(json.dumps(rollup))
    assert not early.conflicts
    (conflict,) = late.conflicts
    assert conflict.delivery == position_2
    assert conflict.fields == (TradeConflictReason.PRICE,)


@pytest.mark.parametrize(
    "field,value",
    [
        ("price", "100"),
        ("base_quantity", "0.00004000"),
        ("quote_quantity", "0.00298000"),
        ("trade_time", _at_us(15_001).model_dump()),
        ("aggressor", "SELL"),
    ],
)
def test_crypto_trade_same_key_wire_fields_must_be_supported_by_evidence(field, value):
    known = _at_ms(1000)
    delivery = _delivery(
        101, 0, trade_time=_at_ms(15), quote_quantity="0.00297000", aggressor=TradeAggressor.BUY
    ).model_copy(update={"quote_quantity_first_known": known, "aggressor_first_known": known})
    view = project_crypto_trades([delivery], cutoff=known)
    (execution,) = view.executions
    item = execution.model_dump(mode="json")
    item["trade"][field] = value
    wire = view.model_dump(mode="json") | {"executions": [item]}

    with pytest.raises(ValidationError, match="match the replay"):
        CryptoTradeExecution(**item)
    with pytest.raises(ValidationError, match="match the replay"):
        CryptoTradeExecution.model_validate_json(json.dumps(item))
    with pytest.raises(ValidationError, match="match the replay"):
        CryptoTradeProjection(**wire)
    with pytest.raises(ValidationError, match="match the replay"):
        CryptoTradeProjection.model_validate_json(json.dumps(wire))


@pytest.mark.parametrize("field", ("quote_quantity", "aggressor"))
def test_crypto_trade_wire_cannot_claim_a_raw_field_before_its_own_clock(field):
    delivery = _delivery(
        101, 0, quote_quantity="0.00297000", aggressor=TradeAggressor.BUY
    ).model_copy(
        update={
            "quote_quantity_first_known": _at_ms(3000),
            "aggressor_first_known": _at_ms(3000),
        }
    )
    early = project_crypto_trades([delivery], cutoff=_at_ms(2999))
    (execution,) = early.executions
    assert execution.trade.quote_quantity is None
    assert execution.trade.aggressor is TradeAggressor.UNKNOWN
    item = execution.model_dump(mode="json")
    item["trade"][field] = delivery.trade.model_dump(mode="json")[field]
    with pytest.raises(ValidationError, match="match the replay"):
        CryptoTradeExecution.model_validate_json(json.dumps(item))
    with pytest.raises(ValidationError, match="match the replay"):
        CryptoTradeProjection.model_validate_json(
            json.dumps(early.model_dump(mode="json") | {"executions": [item]})
        )

    late = project_crypto_trades([delivery], cutoff=_at_ms(3000))
    (execution,) = late.executions
    assert execution.trade.quote_quantity == delivery.trade.quote_quantity
    assert execution.trade.aggressor is TradeAggressor.BUY
    assert CryptoTradeExecution.model_validate_json(execution.model_dump_json()) == execution
    assert CryptoTradeProjection.model_validate_json(late.model_dump_json()) == late


@pytest.fixture(params=("empty", "empty_pinned", "filtered", "visible"))
def crypto_replay_context(request):
    cutoff = _at_ms(2000)
    if request.param == "empty":
        return (), cutoff, None, 0
    pin = SourceRevisionPin(source="synthetic", dataset="trades", revision="v1")
    if request.param == "empty_pinned":
        return (), cutoff, pin, 0
    revision = "v2" if request.param == "filtered" else "v1"
    delivery = _delivery(101, 0, source=_archive(revision=revision, revision_known=cutoff))
    return (delivery,), cutoff, pin, int(revision == "v1")


@pytest.mark.parametrize("field,bad_value", [("cutoff", "invalid"), ("pin", "invalid")])
def test_crypto_trade_rejects_wrong_replay_context_type(crypto_replay_context, field, bad_value):
    deliveries, cutoff, pin, _ = crypto_replay_context
    context = {"cutoff": cutoff, "pin": pin} | {field: bad_value}
    with pytest.raises(TypeError, match=field):
        project_crypto_trades(iter(deliveries), **context)


def test_crypto_trade_validates_replay_context_even_without_deliveries():
    cutoff = _at_ms(2000)
    pin = SourceRevisionPin(source="synthetic", dataset="trades", revision="v1")
    with pytest.raises(ValidationError, match="unit"):
        project_crypto_trades([], cutoff=cutoff.model_copy(update={"unit": "s"}), pin=pin)
    with pytest.raises(ValidationError, match="revision"):
        project_crypto_trades([], cutoff=cutoff, pin=pin.model_copy(update={"revision": ""}))


def test_crypto_trade_revalidates_raw_evidence_before_filtering():
    delivery = _delivery(101, 0)
    invalid_time = _at_ms(1).model_copy(update={"unit": "s"})
    publication = RevisionRecord(
        capability_id="fixture",
        schema_version="1",
        source="synthetic",
        revision_id="published",
        content_digest="digest",
        files=(RevisionFile(path="trades.json", digest="digest", size=1),),
    )
    bad_file = publication.files[0].model_copy(update={"path": "../trades.json"})
    for changes, field in (
        ({"trade": delivery.trade.model_copy(update={"price": "-99"})}, "price"),
        ({"price_first_known": invalid_time}, "price_first_known"),
        (
            {"clocks": delivery.clocks.model_copy(update={"receipt": invalid_time})},
            "clocks.receipt",
        ),
        (
            {
                "source": delivery.source.model_copy(
                    update={"locator": delivery.source.locator.model_copy(update={"position": -1})}
                )
            },
            "position",
        ),
        (
            {
                "source": delivery.source.model_copy(
                    update={"publication": publication.model_copy(update={"files": (bad_file,)})}
                )
            },
            "publication.files",
        ),
    ):
        rejected = delivery.model_copy(update=changes)
        pin = SourceRevisionPin(source="other", dataset="trades", revision="v1")
        for selection in (None, pin):
            with pytest.raises(ValidationError, match=field):
                project_crypto_trades([rejected], cutoff=_at_ms(2000), pin=selection)


@pytest.mark.parametrize("container", (list, tuple, iter, deque, frozenset))
def test_crypto_trade_revalidates_publication_files_in_every_container(container):
    delivery = _delivery(101, 0)
    files = (
        RevisionFile(path="trades.json", digest="digest", size=1),
        RevisionFile(path="clock.json", digest="clock", size=2),
    )
    publication = RevisionRecord(
        capability_id="fixture",
        schema_version="1",
        source="synthetic",
        revision_id="published",
        content_digest="digest",
        files=files,
    )
    bad_file = files[0].model_copy(update={"path": "../trades.json"})
    bad_publication = publication.model_copy(update={"files": container([bad_file])})
    invalid = delivery.model_copy(
        update={"source": delivery.source.model_copy(update={"publication": bad_publication})}
    )
    with pytest.raises(ValidationError, match=r"publication.files.0.path"):
        project_crypto_trades([invalid], cutoff=_at_ms(2000))

    expected = tuple(frozenset(files)) if container is frozenset else files
    valid = delivery.model_copy(
        update={
            "source": delivery.source.model_copy(
                update={"publication": publication.model_copy(update={"files": container(files)})}
            )
        }
    )
    view = project_crypto_trades([valid], cutoff=_at_ms(2000))
    assert view.deliveries[0].source.publication.files == expected
    assert CryptoTradeProjection.model_validate_json(view.model_dump_json()) == view


@pytest.mark.parametrize(
    "bad_time,error",
    [
        (SourceInterval(value=1_735_689_602, unit="s"), TypeError),
        (SourceInterval(value=2**63, unit="us"), TypeError),
        (_at_ms(2000).model_copy(update={"unit": "s"}), ValueError),
        (_at_us(2000).model_copy(update={"value": 2**63}), ValueError),
    ],
)
def test_crypto_utc_operations_reject_durations_and_invalid_timestamps(bad_time, error):
    known = _at_ms(1000)
    cutoff = _at_ms(2000)
    window = UtcWindow(start=_at_ms(), end=_at_ms(3000))
    clocks = ObservationClocks(first_known=known)
    source = _rest()
    funding = PublishedFundingRate(
        instrument=_crypto_instrument(CryptoProduct.LINEAR_PERP),
        source=source,
        clocks=clocks,
        event_time=known,
        interval=SourceInterval(value=8, unit="h"),
        rate="-0.0001",
    )
    for consume in (
        known.agrees_with,
        window.contains,
        clocks.is_visible_at,
        ObservationClocks().is_visible_at,
        source.is_visible_at,
        funding.is_visible_at,
    ):
        with pytest.raises(error):
            consume(bad_time)
    with pytest.raises(error):
        window.model_copy(update={"end": bad_time}).contains(cutoff)
    with pytest.raises(error):
        ObservationClocks.model_construct(first_known=bad_time).is_visible_at(cutoff)
    assert known.agrees_with(_at_us(1_000_999))
    assert window.contains(cutoff)
    assert funding.is_visible_at(cutoff)
    assert funding.interval.microseconds == 8 * 3600 * 1_000_000
    assert SourceInterval(value=8, unit="s").microseconds == 8_000_000


def test_crypto_trade_replay_context_round_trips_with_or_without_executions(crypto_replay_context):
    deliveries, cutoff, pin, count = crypto_replay_context
    view = project_crypto_trades(iter(deliveries), cutoff=cutoff, pin=pin)
    assert view.deliveries == deliveries
    assert view.cutoff == cutoff
    assert view.pin == pin
    assert len(view.executions) == count
    assert not view.conflicts
    assert CryptoTradeProjection.model_validate_json(view.model_dump_json()) == view


def _assert_trade_record_rejects_copy(record, field):
    model = type(record)
    with pytest.raises(ValidationError, match=field):
        model(**dict(record))
    with pytest.raises(ValidationError, match=field):
        model.model_validate(dict(record))
    with pytest.raises(ValidationError, match=field):
        model.model_validate(record)
    with pytest.raises(ValidationError, match=field):
        model.model_validate_json(record.model_dump_json(warnings=False))


def test_crypto_trade_constructors_and_visibility_revalidate_nested_evidence():
    cutoff = _at_ms(2000)
    delivery = _delivery(101, 0)
    view = project_crypto_trades([delivery], cutoff=cutoff)
    (execution,) = view.executions
    for record in (delivery, execution, view):
        model = type(record)
        assert model(**dict(record)) == record
        assert model.model_validate(record) == record
        assert model.model_validate_json(record.model_dump_json()) == record
    assert delivery.visible_trade_at(cutoff) == execution.trade

    bad_trade = delivery.trade.model_copy(update={"price": "-99"})
    bad_clock = delivery.price_first_known.model_copy(update={"value": 1, "unit": "s"})
    for invalid, field in (
        (delivery.model_copy(update={"trade": bad_trade}), "trade.price"),
        (delivery.model_copy(update={"price_first_known": bad_clock}), "price_first_known.unit"),
    ):
        _assert_trade_record_rejects_copy(invalid, field)
        with pytest.raises(ValidationError, match=field):
            invalid.visible_trade_at(cutoff)
        invalid_execution = execution.model_copy(
            update={"trade": invalid.trade, "deliveries": (invalid,)}
        )
        _assert_trade_record_rejects_copy(invalid_execution, field)
        _assert_trade_record_rejects_copy(
            view.model_copy(update={"deliveries": (invalid,), "executions": (invalid_execution,)}),
            field,
        )


def test_crypto_trade_constructors_and_visibility_revalidate_copied_replay_context():
    delivery = _delivery(101, 0)
    cutoff = _at_ms(2000)
    invalid_cutoff = cutoff.model_copy(update={"unit": "s"})
    with pytest.raises(ValidationError, match="unit"):
        delivery.visible_trade_at(invalid_cutoff)
    with pytest.raises(TypeError, match="cutoff"):
        delivery.visible_trade_at("invalid")
    empty = project_crypto_trades([], cutoff=cutoff)
    (execution,) = project_crypto_trades([delivery], cutoff=cutoff).executions
    pin = SourceRevisionPin(source="synthetic", dataset="trades", revision="v1")
    for record in (empty, execution):
        _assert_trade_record_rejects_copy(
            record.model_copy(update={"cutoff": invalid_cutoff}), "unit"
        )
        _assert_trade_record_rejects_copy(
            record.model_copy(update={"pin": pin.model_copy(update={"revision": ""})}), "revision"
        )


def test_crypto_trade_delivery_subclass_can_validate_its_declared_fields():
    class LabeledDelivery(TradeDelivery):
        label: str

    original = _delivery(101, 0)
    labeled = LabeledDelivery(**dict(original), label="local")
    assert type(LabeledDelivery.model_validate(labeled)) is LabeledDelivery
    assert LabeledDelivery.model_validate_json(labeled.model_dump_json()) == labeled
    assert labeled.visible_trade_at(_at_ms(2000)) == original.trade


def test_crypto_trade_wire_validates_revision_cutoff_and_execution_context():
    cutoff = _at_ms(3000)
    archive = _delivery(101, 0, source=_archive(revision_known=cutoff))
    another = _delivery(101, 0, source=_archive(dataset="another", revision_known=cutoff))
    pin = SourceRevisionPin(source="synthetic", dataset="trades", revision="v1")
    view = project_crypto_trades([archive, another], cutoff=cutoff, pin=pin)
    (execution,) = view.executions
    assert view.deliveries == (archive, another) and execution.deliveries == (archive,)
    assert execution.pin == view.pin == pin
    assert execution.cutoff == view.cutoff == cutoff
    assert CryptoTradeExecution.model_validate_json(execution.model_dump_json()) == execution
    assert CryptoTradeProjection.model_validate_json(view.model_dump_json()) == view

    for changes in (
        {"cutoff": _at_ms(2999).model_dump()},
        {"pin": None},
        {"pin": pin.model_dump() | {"revision": "v2"}},
        {"pin": pin.model_dump() | {"dataset": "another"}},
    ):
        with pytest.raises(ValidationError):
            CryptoTradeExecution.model_validate_json(
                json.dumps(execution.model_dump(mode="json") | changes)
            )
        with pytest.raises(ValidationError):
            CryptoTradeProjection.model_validate_json(
                json.dumps(view.model_dump(mode="json") | changes)
            )
    with pytest.raises(ValidationError, match="execution cutoff and pin"):
        CryptoTradeProjection.model_validate_json(
            json.dumps(view.model_dump(mode="json") | {"cutoff": _at_ms(3001).model_dump()})
        )


def test_crypto_trade_wire_validates_order_conflict_attribution_and_required_context():
    deliveries = (_delivery(101, 0), _delivery(101, 1, price="100"), _delivery(102, 2))
    view = project_crypto_trades(deliveries, cutoff=_at_ms(3000))
    wire = view.model_dump(mode="json")
    for changed in (
        {"deliveries": list(reversed(wire["deliveries"]))},
        {"executions": list(reversed(wire["executions"]))},
        {"executions": []},
        {"conflicts": []},
        {"conflicts": [wire["conflicts"][0] | {"fields": ["base_quantity"]}]},
    ):
        with pytest.raises(ValidationError, match="ordered delivery replay"):
            CryptoTradeProjection.model_validate_json(json.dumps(wire | changed))

    without_context = {key: wire[key] for key in ("executions", "conflicts")}
    with pytest.raises(ValidationError, match="Field required"):
        CryptoTradeProjection.model_validate_json(json.dumps(without_context))
    execution = wire["executions"][0]
    with pytest.raises(ValidationError, match="Field required"):
        CryptoTradeExecution.model_validate_json(
            json.dumps({key: execution[key] for key in ("trade", "deliveries")})
        )


def test_crypto_trade_keeps_uncertain_optional_fields_in_original_evidence():
    delivery = _delivery(101, 0, quote_quantity="0.00297000", aggressor=TradeAggressor.BUY)
    (execution,) = project_crypto_trades([delivery], cutoff=_at_ms(2000)).executions
    assert execution.trade.quote_quantity is None
    assert execution.trade.aggressor is TradeAggressor.UNKNOWN
    assert execution.deliveries == (delivery,)
    assert delivery.trade.quote_quantity == "0.00297000"
    assert delivery.trade.aggressor is TradeAggressor.BUY


def test_crypto_trade_revision_pins_isolate_corrections_and_scope():
    v1 = _delivery(101, 0, source=_archive(revision_known=_at_ms(1000)))
    v2 = _delivery(
        101,
        0,
        source=_archive("trades", "v2", revision_known=_at_ms(4000), digest="b" * 64),
        price="100",
        known=_at_ms(2000),
    )
    unrelated = _delivery(
        101, 0, source=_archive("other", "v2", revision_known=_at_ms(1000)), price="103"
    )
    pins = tuple(
        SourceRevisionPin(source="synthetic", dataset="trades", revision=version)
        for version in ("v1", "v2")
    )
    deliveries = [v1, v2, unrelated]
    assert not project_crypto_trades(deliveries, cutoff=_at_ms(5000)).executions
    assert not project_crypto_trades(deliveries, cutoff=_at_ms(3000), pin=pins[1]).executions
    for pin, expected in zip(pins, (v1, v2), strict=True):
        view = project_crypto_trades(deliveries, cutoff=_at_ms(4000), pin=pin)
        (item,) = view.executions
        assert item.deliveries == (expected,)
        assert item.trade.price == expected.trade.price
        assert not view.conflicts


def test_crypto_trade_equal_time_preserves_delivery_order_and_side():
    trades = [
        _delivery(id_, position, aggressor=TradeAggressor.from_buyer_maker(flag)).model_copy(
            update={"aggressor_first_known": _at_ms(1000)}
        )
        for position, (id_, flag) in enumerate(((102, True), (101, False)))
    ]
    assert TradeAggressor.from_buyer_maker(None) is TradeAggressor.UNKNOWN
    result = project_crypto_trades(trades, cutoff=_at_ms(2000))
    assert [
        (ex.trade.trade_id, ex.trade.aggressor, ex.trade.trade_time) for ex in result.executions
    ] == [("102", TradeAggressor.SELL, _at_us(15_000)), ("101", TradeAggressor.BUY, _at_us(15_000))]
    assert not result.conflicts
    with pytest.raises(ValidationError):
        Tick(symbol="IF2412", exchange=Exchange.CFFEX, ts=datetime(2024, 1, 2), trade_id="102")


def _candle_values(*, instrument=None, source=None):
    return {
        "instrument": instrument or _crypto_instrument(),
        "source": source or _rest("candles"),
        "clocks": ObservationClocks(first_known=_at_ms(60_001)),
        "interval": SourceInterval(value=1, unit="m"),
        "window": UtcWindow(start=_at_ms(), end=_at_ms(59_999), end_inclusive=True),
        "open": "93599.90",
        "high": "93620.000",
        "low": "93500.30",
        "close": "93600.00",
    }


def test_crypto_closed_spot_minute_round_trips_all_nine_fields():
    values = _candle_values(source=_archive("spot-minutes"))
    numbers = {
        "open": values["open"],
        "high": values["high"],
        "low": values["low"],
        "close": values["close"],
        "base_volume": "0.00123000",
        "quote_volume": "115.1283000",
        "trade_count": 2,
        "taker_buy_base_volume": "0.00023000",
        "taker_buy_quote_volume": "21.528000",
    }
    minute = SpotClosedMinute.model_validate(values | numbers)
    wire = minute.model_dump_json()
    recovered = SpotClosedMinute.model_validate_json(wire)
    assert recovered.model_dump(include=set(numbers)) == numbers
    assert recovered.model_dump_json() == wire
    assert recovered.window.end_microseconds == _at_ms(60_000).microseconds
    assert not recovered.is_visible_at(_at_ms(99_999))
    provisional = SpotCandleUpdate.model_validate(
        values | {"base_volume": numbers["base_volume"], "closed": False}
    )
    with pytest.raises(ValidationError):
        SpotClosedMinute.model_validate(provisional.model_dump() | numbers)
    with pytest.raises(ValidationError):
        SpotClosedMinute.model_validate(values | numbers | {"closed": False})
    for changes in (
        {"closed": 1},
        {"trade_count": 2.0},
        {"base_volume": "NaN"},
        {"taker_buy_base_volume": "0.01"},
        {"interval": {"value": 1, "unit": "s"}},
        {"open": "0.00"},
        {"source": {"source": "s", "dataset": "m", "locator": {"kind": "rest", "row": 0}}},
        {"internal_detail": "unknown"},
    ):
        with pytest.raises(ValidationError):
            SpotClosedMinute.model_validate(values | numbers | changes)


def test_crypto_candle_finality_and_field_timing_are_visible_only_when_supported():
    early = _at_ms(10_000)
    end = _at_ms(60_000)
    field_clocks = _candle_clocks(_SPOT_UPDATE_FIELDS, early)
    values = _candle_values() | {
        "base_volume": "1.000",
        "clocks": ObservationClocks(first_known=early),
        "field_clocks": field_clocks,
    }
    final = SpotCandleUpdate.model_validate(values | {"closed": True})
    assert final.is_visible_at(early)
    assert not final.is_closed_at(early)
    assert final.is_closed_at(end)
    for cutoff in (early, end):
        provisional = SpotCandleUpdate.model_validate(values | {"closed": False})
        assert provisional.is_visible_at(cutoff)
        assert not provisional.is_closed_at(cutoff)
    with pytest.raises(ValidationError):
        SpotCandleUpdate.model_validate(values | {"closed": "true"})


_OHLC_FIELDS = ("open", "high", "low", "close")
_SPOT_UPDATE_FIELDS = (*_OHLC_FIELDS, "base_volume", "finality")
_SPOT_MINUTE_FIELDS = (
    *_SPOT_UPDATE_FIELDS,
    "quote_volume",
    "trade_count",
    "taker_buy_base_volume",
    "taker_buy_quote_volume",
)
_SPOT_VOLUME_FIELDS = {
    "base_volume": "1.000",
    "quote_volume": "100.00",
    "trade_count": 2,
    "taker_buy_base_volume": "0.500",
    "taker_buy_quote_volume": "50.00",
}


def _candle_clocks(fields, known):
    return tuple(CandleFieldClock(field=field, first_known=known) for field in fields)


def _spot_candle_payload(model, *, source=None):
    volumes = {"base_volume": "1.000"} if model is SpotCandleUpdate else _SPOT_VOLUME_FIELDS
    return _candle_values(source=source) | volumes | {"closed": True}


@pytest.mark.parametrize(
    "model,required,field",
    [
        *((SpotCandleUpdate, _SPOT_UPDATE_FIELDS, field) for field in _SPOT_UPDATE_FIELDS),
        *((SpotClosedMinute, _SPOT_MINUTE_FIELDS, field) for field in _SPOT_MINUTE_FIELDS),
    ],
)
def test_crypto_spot_candle_requires_each_field_clock_after_window_end(model, required, field):
    ready, late = _at_ms(61_000), _at_ms(300_000)
    other_clocks = _candle_clocks((name for name in required if name != field), ready)
    payload = _spot_candle_payload(model)
    for clock in ((), _candle_clocks((field,), None), _candle_clocks((field,), late)):
        candle = model.model_validate(payload | {"field_clocks": (*other_clocks, *clock)})
        assert model.model_validate_json(candle.model_dump_json()) == candle
        assert candle.window.end_microseconds < ready.microseconds
        assert not candle.is_visible_at(ready)
        if isinstance(candle, SpotCandleUpdate):
            assert not candle.is_closed_at(ready)
            assert candle.is_closed_at(late) == bool(clock and clock[0].first_known)
        assert candle.is_visible_at(late) == bool(clock and clock[0].first_known)
    complete = model.model_validate(payload | {"field_clocks": _candle_clocks(required, ready)})
    assert complete.is_visible_at(ready)
    if isinstance(complete, SpotCandleUpdate):
        assert complete.is_closed_at(ready)


@pytest.mark.parametrize("model", (SpotCandleUpdate, SpotClosedMinute))
def test_crypto_spot_candle_preserves_history_without_flag_or_field_clocks(model):
    cutoff = _at_ms(61_000)
    payload = _spot_candle_payload(model)
    for value in (payload, payload | {"field_clocks": []}):
        candle = model.model_validate(value)
        assert candle.closed is True
        assert not candle.is_visible_at(cutoff)
        if isinstance(candle, SpotCandleUpdate):
            assert not candle.is_closed_at(cutoff)
    required = _SPOT_UPDATE_FIELDS if model is SpotCandleUpdate else _SPOT_MINUTE_FIELDS
    payload.pop("closed")
    payload["field_clocks"] = _candle_clocks(
        (field for field in required if field != "finality"), cutoff
    )
    for value in (payload, payload | {"closed": None}):
        candle = model.model_validate(value)
        assert candle.closed is None
        assert candle.base_volume == "1.000"
        assert not candle.is_visible_at(cutoff)
        if isinstance(candle, SpotCandleUpdate):
            assert not candle.is_closed_at(cutoff)


def test_crypto_closed_spot_minute_checks_archive_revision_and_row_independently():
    cutoff = _at_ms(61_000)
    source = _archive("spot-minutes")
    payload = _spot_candle_payload(SpotClosedMinute, source=source) | {
        "field_clocks": _candle_clocks(_SPOT_MINUTE_FIELDS, cutoff),
    }
    assert not SpotClosedMinute.model_validate(payload).is_visible_at(cutoff)
    late = _at_ms(300_000)
    payload["source"] = _archive("spot-minutes", revision_known=late)
    assert not SpotClosedMinute.model_validate(payload).is_visible_at(cutoff)
    assert SpotClosedMinute.model_validate(payload).is_visible_at(late)
    payload["clocks"] = ObservationClocks(receipt=cutoff)
    assert not SpotClosedMinute.model_validate(payload).is_visible_at(late)


def test_crypto_closed_spot_minute_cannot_be_visible_before_window_end():
    early, end = _at_ms(10_000), _at_ms(60_000)
    candle = SpotClosedMinute.model_validate(
        _spot_candle_payload(SpotClosedMinute)
        | {
            "clocks": ObservationClocks(first_known=early),
            "field_clocks": _candle_clocks(_SPOT_MINUTE_FIELDS, early),
        }
    )
    assert not candle.is_visible_at(early)
    assert candle.is_visible_at(end)


@pytest.mark.parametrize(
    "role,extra_fields,evidence",
    [
        (PerpetualPriceRole.TRADE, ("base_volume",), {"base_volume": "0.00"}),
        (PerpetualPriceRole.MARK, (), {}),
        (PerpetualPriceRole.INDEX, ("index_reference",), {"index_reference": "BTCUSDT-index"}),
    ],
)
def test_crypto_perpetual_price_role_requires_its_own_field_clocks(role, extra_fields, evidence):
    required = (*_OHLC_FIELDS, *extra_fields)
    cutoff, late = _at_ms(61_000), _at_ms(300_000)
    payload = (
        _candle_values(instrument=_crypto_instrument(CryptoProduct.LINEAR_PERP))
        | {"role": role}
        | evidence
    )
    assert not PerpetualPriceCandle.model_validate(payload).is_visible_at(cutoff)
    for field in required:
        other_clocks = _candle_clocks((name for name in required if name != field), cutoff)
        missing = PerpetualPriceCandle.model_validate(payload | {"field_clocks": other_clocks})
        delayed = PerpetualPriceCandle.model_validate(
            payload | {"field_clocks": (*other_clocks, *_candle_clocks((field,), late))}
        )
        assert not missing.is_visible_at(late)
        assert not delayed.is_visible_at(cutoff)
        assert delayed.is_visible_at(late)
    known = PerpetualPriceCandle.model_validate(
        payload | {"field_clocks": _candle_clocks(required, cutoff)}
    )
    assert known.is_visible_at(cutoff)
    early, end = _at_ms(10_000), _at_ms(60_000)
    before_close = PerpetualPriceCandle.model_validate(
        payload
        | {
            "clocks": ObservationClocks(first_known=early),
            "field_clocks": _candle_clocks(required, early),
        }
    )
    assert not before_close.is_visible_at(early)
    assert before_close.is_visible_at(end)


@pytest.mark.parametrize("base", list(CryptoBaseAsset))
def test_crypto_perpetual_price_roles_keep_separate_provenance_and_volume(base):
    instrument = _crypto_instrument(CryptoProduct.LINEAR_PERP, base)
    records = {}
    for role, close, volume, index in (
        (PerpetualPriceRole.TRADE, "93599.90", "0.00", None),
        (PerpetualPriceRole.MARK, "93594.70", None, None),
        (PerpetualPriceRole.INDEX, "93612.70595745", None, f"{base}USDT-index"),
    ):
        values = _candle_values(instrument=instrument, source=_archive(f"{role}-minutes"))
        candle = PerpetualPriceCandle.model_validate(
            values | {"role": role, "close": close, "base_volume": volume, "index_reference": index}
        )
        assert PerpetualPriceCandle.model_validate_json(candle.model_dump_json()) == candle
        assert candle.close == close
        assert candle.base_volume == volume
        assert candle.index_reference == index
        assert candle.source.dataset == f"{role}-minutes"
        records[role] = candle
    for role, changes in (
        (PerpetualPriceRole.INDEX, {"index_reference": None}),
        (PerpetualPriceRole.INDEX, {"base_volume": "0"}),
        (PerpetualPriceRole.MARK, {"base_volume": "0"}),
        (PerpetualPriceRole.TRADE, {"base_volume": None}),
        (PerpetualPriceRole.TRADE, {"index_reference": "unrelated"}),
        (PerpetualPriceRole.TRADE, {"instrument": _crypto_instrument()}),
    ):
        with pytest.raises(ValidationError):
            PerpetualPriceCandle.model_validate(records[role].model_dump() | changes)


def test_crypto_published_funding_preserves_fraction_interval_offset_and_revision_visibility():
    first_known = _at_ms(4000)
    values = {
        "instrument": _crypto_instrument(CryptoProduct.LINEAR_PERP),
        "source": _archive("funding", "v1", revision_known=first_known),
        "clocks": ObservationClocks(receipt=_at_ms(3000)),
        "rate": "-0.00010000",
        "interval": SourceInterval(value=8, unit="h"),
        "event_time": _at_ms(15),
    }
    v1 = PublishedFundingRate.model_validate(values)
    v2 = PublishedFundingRate.model_validate(
        values
        | {
            "source": _archive("funding", "v2", revision_known=_at_ms(5000), digest="b" * 64),
            "clocks": ObservationClocks(first_known=first_known),
            "rate": "0.00000000",
            "interval": SourceInterval(value=240, unit="m"),
        }
    )
    for observation in (v1, v2):
        wire = observation.model_dump_json()
        assert PublishedFundingRate.model_validate_json(wire).model_dump_json() == wire
        assert observation.event_time.microseconds - _CRYPTO_MIDNIGHT_US == 15_000
    assert v1.rate == "-0.00010000"
    assert v1.interval == SourceInterval(value=8, unit="h")
    assert not v1.is_visible_at(_at_ms(90_000))
    assert v2.rate == "0.00000000"
    assert v2.interval == SourceInterval(value=240, unit="m")
    assert not v2.is_visible_at(_at_ms(4000))
    assert v2.is_visible_at(_at_ms(5000))
    for changes in (
        {"rate": None},
        {"rate": "Infinity"},
        {"rate": "NaN"},
        {"rate": -0.0001},
        {"interval": {"value": 8}},
        {"interval": {"value": 0, "unit": "h"}},
        {"interval": {"value": 8, "unit": "unknown"}},
        {"instrument": _crypto_instrument()},
        {"payment_amount": "0.01"},
        {"kind": "funding_forecast"},
        {"kind": "funding_payment"},
    ):
        with pytest.raises(ValidationError):
            PublishedFundingRate.model_validate(values | changes)
    with pytest.raises(ValidationError, match="rate"):
        PublishedFundingRate.model_validate({k: v for k, v in values.items() if k != "rate"})
