import json
import math
from collections import deque
from datetime import date, datetime
from decimal import Decimal
from sys import float_info

import pytest
from pydantic import ValidationError

from joseph_api import (
    CryptoQuantity,
    CryptoQuantityCheck,
    CryptoQuantityRule,
    CryptoQuantityScope,
    EpochTimestamp,
    ExecutionReport,
    ExecutionReportKind,
    LogicalOrder,
    OrderBookMargin,
    OrderBookPosition,
    OrderBookSnapshot,
    OrderCommand,
    PhysicalOrder,
    QuantityRuleStatus,
    check_crypto_quantity,
    execution,
    venue,
)


def test_budget_order_round_trip() -> None:
    command = OrderCommand(
        order_id="buy",
        symbol="ABC",
        side="BUY",
        offset="OPEN",
        type="MARKET",
        cash_budget=10,
        as_of=datetime(2026, 1, 2, 12),
        after=("sell",),
    )
    assert OrderCommand.model_validate_json(command.model_dump_json()) == command
    assert command.quantity is None
    assert command.as_of == datetime(2026, 1, 2, 12)


def test_command_has_no_fill_policy(order: OrderCommand) -> None:
    assert "timing" not in OrderCommand.model_fields
    with pytest.raises(ValidationError):
        OrderCommand.model_validate(order.model_dump() | {"timing": "next_open"})


def test_exact_fill_round_trip_preserves_adjacent_values() -> None:
    reports = []
    for exact in ("1186913.965087281795", "1186913.965087281796"):
        report = ExecutionReport(
            report_id="r",
            order_id="o",
            kind=ExecutionReportKind.FILL,
            gateway_id="g",
            venue_clock=datetime(2026, 1, 3),
            price=8.421,
            quantity=float(exact),
            exact_quantity=exact,
            terminal=True,
            trading_day=date(2026, 1, 3),
        )
        reports.append(ExecutionReport.model_validate_json(report.model_dump_json()))
    assert reports[0].quantity == reports[1].quantity
    assert reports[0].exact_quantity == "1186913.965087281795"
    assert reports[1].exact_quantity == "1186913.965087281796"
    assert reports[0].terminal is True


@pytest.mark.parametrize("model", [OrderCommand, LogicalOrder, PhysicalOrder])
def test_funding_form_round_trips_and_keeps_after(model: type[OrderCommand]) -> None:
    data = {
        "order_id": "buy",
        "symbol": "ABC",
        "side": "BUY",
        "offset": "OPEN",
        "type": "MARKET",
        "funding_order_ids": ["sell"],
        "after": ["prior"],
        "as_of": "2026-01-02T12:00:00",
    }
    if model is LogicalOrder:
        data.update(decision_id="decision", leg=1)
    instance = model.model_validate(data)
    assert model.model_validate_json(instance.model_dump_json()) == instance
    assert instance.funding_order_ids == ("sell",)
    assert instance.after == ("prior",)
    if isinstance(instance, PhysicalOrder):
        assert instance.as_command().funding_order_ids == ("sell",)


@pytest.mark.parametrize(
    "changes",
    [
        {"quantity": None},
        {"quantity": 1, "cash_budget": 10},
        {"quantity": None, "cash_budget": 0},
        {"quantity": None, "cash_budget": float("inf")},
        {"quantity": None, "funding_order_ids": []},
        {"quantity": None, "funding_order_ids": [""]},
        {"quantity": None, "funding_order_ids": ["sell"], "side": "SELL"},
        {"quantity": None, "cash_budget": 1, "side": "SELL"},
        {"quantity": None, "cash_budget": 1, "funding_order_ids": ["sell"]},
    ],
)
def test_invalid_order_forms_rejected(order: OrderCommand, changes: dict) -> None:
    with pytest.raises(ValidationError):
        OrderCommand.model_validate(order.model_dump() | changes)


@pytest.mark.parametrize(
    "exact", ["0", "-1", "+1", "01", "1.0", "1.", "1e0", "NaN", "Infinity", " 1", "0.0"]
)
def test_invalid_exact_quantities_rejected(
    order: OrderCommand, fill: ExecutionReport, exact: str
) -> None:
    for model in (order, fill):
        with pytest.raises(ValidationError):
            type(model).model_validate(
                model.model_dump() | {"quantity": 1, "exact_quantity": exact}
            )


def test_exact_quantity_projection_and_amount_exclusivity(
    order: OrderCommand, fill: ExecutionReport
) -> None:
    for model in (order, fill):
        with pytest.raises(ValidationError):
            type(model).model_validate(model.model_dump() | {"quantity": 1, "exact_quantity": "2"})
    with pytest.raises(ValidationError):
        OrderCommand.model_validate(
            order.model_dump() | {"quantity": None, "cash_budget": 10, "exact_quantity": "1"}
        )
    exact_order = OrderCommand.model_validate(
        order.model_dump() | {"quantity": 0.000000000001, "exact_quantity": "0.000000000001"}
    )
    assert (
        OrderCommand.model_validate_json(exact_order.model_dump_json()).exact_quantity
        == "0.000000000001"
    )


@pytest.mark.parametrize("field,value", [("terminal", True), ("exact_quantity", "2")])
def test_non_fill_rejects_exact_fill_fields(
    fill: ExecutionReport, field: str, value: object
) -> None:
    data = fill.model_dump() | {
        "kind": "placed",
        "price": None,
        "quantity": None,
        "trading_day": None,
        field: value,
    }
    with pytest.raises(ValidationError):
        ExecutionReport.model_validate(data)


@pytest.fixture
def order() -> OrderCommand:
    return OrderCommand(
        order_id="order-1",
        symbol="ABC",
        side="BUY",
        offset="OPEN",
        type="LIMIT",
        quantity=2,
        as_of=datetime(2026, 1, 2, 12),
    )


@pytest.fixture
def fill() -> ExecutionReport:
    return ExecutionReport(
        report_id="report-1",
        order_id="order-1",
        kind=ExecutionReportKind.FILL,
        gateway_id="gateway-1",
        venue_clock=datetime(2026, 1, 3, 9),
        price=10,
        quantity=2,
        trading_day=date(2026, 1, 3),
    )


@pytest.mark.parametrize("fixture_name", ["order", "fill"])
def test_round_trip_and_unknown_fields(fixture_name: str, request: pytest.FixtureRequest) -> None:
    model = request.getfixturevalue(fixture_name)
    data = model.model_dump(mode="json")
    assert type(model).model_validate(data) == model
    with pytest.raises(ValidationError):
        type(model).model_validate({**data, "unexpected": True})
    with pytest.raises(ValidationError):
        model.order_id = "changed"


@pytest.mark.parametrize("missing", ["price", "quantity", "trading_day"])
def test_fill_requires_all_fill_fields(fill: ExecutionReport, missing: str) -> None:
    data = fill.model_dump(mode="json")
    data[missing] = None
    with pytest.raises(ValidationError):
        ExecutionReport.model_validate(data)


@pytest.mark.parametrize("field", ["price", "quantity"])
@pytest.mark.parametrize("value", [0, -1])
def test_fill_rejects_non_positive_values(fill: ExecutionReport, field: str, value: float) -> None:
    data = fill.model_dump(mode="json")
    data[field] = value
    with pytest.raises(ValidationError):
        ExecutionReport.model_validate(data)


@pytest.mark.parametrize("kind", [kind for kind in ExecutionReportKind if kind != "fill"])
@pytest.mark.parametrize("field", ["price", "quantity", "trading_day"])
def test_non_fill_rejects_fill_fields(
    fill: ExecutionReport, kind: ExecutionReportKind, field: str
) -> None:
    data = fill.model_dump(mode="json")
    data.update(kind=kind, price=None, quantity=None, trading_day=None)
    data[field] = "2026-01-03" if field == "trading_day" else 1
    with pytest.raises(ValidationError):
        ExecutionReport.model_validate(data)


def test_after_default_and_round_trip(order: OrderCommand) -> None:
    assert order.after == ()
    dependent = order.model_copy(update={"after": ("one", "two", "three")})
    assert OrderCommand.model_validate(dependent.model_dump(mode="json")) == dependent


@pytest.mark.parametrize("field", ["order_id", "symbol", "quantity", "price"])
def test_order_constraints(order: OrderCommand, field: str) -> None:
    data = order.model_dump(mode="json")
    data[field] = "" if field in {"order_id", "symbol"} else 0
    with pytest.raises(ValidationError):
        OrderCommand.model_validate(data)


def test_legacy_fill_serializes_without_new_fields(fill: ExecutionReport) -> None:
    expected = {
        "report_id": "report-1",
        "order_id": "order-1",
        "kind": "fill",
        "gateway_id": "gateway-1",
        "venue_clock": "2026-01-03T09:00:00",
        "reason": None,
        "price": 10.0,
        "quantity": 2.0,
        "trading_day": "2026-01-03",
    }
    assert fill.model_dump(mode="json") == expected
    assert json.loads(fill.model_dump_json()) == expected


def test_fill_fee_and_synthetic_metadata_round_trip(fill: ExecutionReport) -> None:
    data = fill.model_dump() | {
        "fee": 0.0,
        "synthetic": {
            "method": "greedy",
            "unmet_constraints": ["volume"],
            "price_deviation_bps": 0.0,
            "review_warning": True,
        },
    }
    report = ExecutionReport.model_validate(data)
    assert ExecutionReport.model_validate_json(report.model_dump_json()) == report
    assert report.fee == 0
    assert report.synthetic.review_warning
    with pytest.raises(ValidationError):
        ExecutionReport.model_validate(data | {"fee": -0.01})
    with pytest.raises(ValidationError):
        ExecutionReport.model_validate(
            data | {"kind": "placed", "price": None, "quantity": None, "trading_day": None}
        )


def test_venue_public_names_unchanged() -> None:
    expected = {
        "Any",
        "BaseModel",
        "ConfigDict",
        "Field",
        "Literal",
        "RecoveryAccountSnapshot",
        "RecoveryApplicationEvidence",
        "RecoveryCommandState",
        "RecoveryDirection",
        "RecoveryPositionSnapshot",
        "RecoveryQueryResult",
        "RecoveryQueryStatus",
        "RecoveryReadiness",
        "RecoveryScope",
        "StrEnum",
        "VenueExecutionObservation",
        "VenueOffset",
        "VenueOrderKind",
        "VenueOrderObservation",
        "VenueReport",
        "VenueReportKind",
        "VenueSide",
        "date",
        "datetime",
        "model_validator",
    }
    assert {name for name in vars(venue) if not name.startswith("_")} == expected
    defined = {
        name
        for name in expected
        if getattr(getattr(venue, name), "__module__", None) == venue.__name__
    }
    defined |= {"VenueSide", "VenueOffset", "RecoveryDirection"}
    assert not defined.intersection(name for name in vars(execution) if not name.startswith("_"))


@pytest.mark.parametrize("field", ["quantity", "price"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_order_rejects_non_finite_numbers(order: OrderCommand, field: str, value: float) -> None:
    data = order.model_dump()
    data[field] = value
    with pytest.raises(ValidationError):
        OrderCommand.model_validate(data)


@pytest.mark.parametrize("field", ["price", "quantity"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_fill_rejects_non_finite_numbers(fill: ExecutionReport, field: str, value: float) -> None:
    data = fill.model_dump()
    data[field] = value
    with pytest.raises(ValidationError):
        ExecutionReport.model_validate(data)


@pytest.mark.parametrize("field", ["report_id", "order_id", "gateway_id"])
def test_report_identifiers_are_not_empty(fill: ExecutionReport, field: str) -> None:
    data = fill.model_dump()
    data[field] = ""
    with pytest.raises(ValidationError):
        ExecutionReport.model_validate(data)


def test_command_after_names_no_empty_order(order: OrderCommand) -> None:
    data = order.model_dump()
    data["after"] = ("close", "")
    with pytest.raises(ValidationError):
        OrderCommand.model_validate(data)


def test_logical_and_physical_order_round_trip(order: OrderCommand) -> None:
    logical = LogicalOrder.model_validate(
        order.model_dump() | {"decision_id": "decision-1", "leg": 2}
    )
    physical = PhysicalOrder.model_validate(
        order.model_dump()
        | {
            "order_id": "physical-1",
            "logical_order_id": logical.order_id,
            "deadline": datetime(2026, 1, 3, 10),
        }
    )
    for model in (logical, physical):
        data = model.model_dump(mode="json")
        assert type(model).model_validate(data) == model
        with pytest.raises(ValidationError):
            type(model).model_validate({**data, "unexpected": True})
        with pytest.raises(ValidationError):
            model.order_id = "changed"
    assert physical.logical_order_id == logical.order_id
    assert physical.deadline == datetime(2026, 1, 3, 10)
    command = physical.as_command()
    assert isinstance(command, OrderCommand)
    assert command.order_id == "physical-1"
    assert command.model_dump(exclude={"order_id"}) == order.model_dump(exclude={"order_id"})
    assert not hasattr(command, "deadline")
    assert not hasattr(command, "logical_order_id")


def test_direct_physical_order_needs_no_logical_order(order: OrderCommand) -> None:
    physical = PhysicalOrder.model_validate(order.model_dump())
    assert physical.logical_order_id is None
    assert physical.deadline is None
    assert physical.as_command() == order


def test_order_book_snapshot_round_trip_and_missing_values() -> None:
    snapshot = OrderBookSnapshot(
        positions=(OrderBookPosition(symbol="IF", current_long=2, estimated_long=5),),
        margins=(OrderBookMargin(account_id="account-1", margin_current=288_000),),
    )
    data = snapshot.model_dump(mode="json")
    restored = OrderBookSnapshot.model_validate(data)
    assert restored == snapshot
    assert math.isnan(restored.positions[0].current_short)
    assert math.isnan(restored.positions[0].estimated_short)
    assert math.isnan(restored.margins[0].margin_max)
    with pytest.raises(ValidationError):
        OrderBookSnapshot.model_validate({**data, "unexpected": True})
    with pytest.raises(ValidationError):
        OrderBookPosition(symbol="IF", current_long=float("inf"))
    with pytest.raises(ValidationError):
        OrderBookMargin(account_id="account-1", margin_max=float("inf"))
    with pytest.raises(ValidationError):
        OrderBookPosition(symbol="IF", current_long={"not": "a number"})
    with pytest.raises(ValidationError):
        OrderBookMargin(account_id="account-1", margin_max=["not", "a", "number"])


class _ForeignClock(datetime):
    nanosecond = 789


@pytest.mark.parametrize(
    "clock",
    [
        "2026-01-02T12:00:00.123456789Z",
        b"2026-01-02T12:00:00.123456789Z",
        bytearray(b"2026-01-02T12:00:00.123456789Z"),
        _ForeignClock(2026, 1, 2, 12, microsecond=123456),
        1.123456789,
        Decimal("1.123456789"),
        True,
        "1.123456e-5",
        {"type": "epoch_ns_v1", "epoch_ns": False},
        {"type": "epoch_ns_v1", "epoch_ns": 1.5},
        {"type": "epoch_ns_v1", "epoch_ns": "01"},
        {"type": "epoch_ns_v1", "epoch_ns": "-9223372036854775808"},
    ],
)
def test_execution_clocks_refuse_lossy_input(order, fill, clock):
    with pytest.raises(ValidationError):
        OrderCommand.model_validate(order.model_dump() | {"as_of": clock})
    with pytest.raises(ValidationError):
        PhysicalOrder.model_validate(order.model_dump() | {"deadline": clock})
    with pytest.raises(ValidationError):
        ExecutionReport.model_validate(fill.model_dump() | {"venue_clock": clock})


def test_unvalidated_clock_copy_cannot_serialize_at_lower_precision(order):
    copied = order.model_copy(update={"as_of": _ForeignClock(2026, 1, 2, 12)})
    with pytest.raises(ValueError, match="unsupported execution clock type"):
        copied.model_dump_json()


def test_execution_clock_wire_precision(order, fill):
    from joseph_api.clock import EpochNanosecond

    text = "2026-01-02T12:00:00.123456Z"
    for clock in (text, text.encode(), datetime.fromisoformat(text)):
        command = OrderCommand.model_validate(order.model_dump() | {"as_of": clock})
        assert json.loads(command.model_dump_json())["as_of"] == text
    first = EpochNanosecond.parse("2026-01-02T12:00:00.123456789Z")
    second = EpochNanosecond(first.epoch_ns + 1)
    physical = PhysicalOrder.model_validate(
        order.model_dump() | {"as_of": first, "deadline": second}
    )
    report = ExecutionReport.model_validate(fill.model_dump() | {"venue_clock": second})
    for obj, field, expected in (
        (physical, "as_of", first),
        (physical, "deadline", second),
        (report, "venue_clock", second),
    ):
        wire = obj.model_dump_json()
        assert json.loads(wire)[field] == {
            "type": "epoch_ns_v1",
            "epoch_ns": str(expected.epoch_ns),
        }
        assert getattr(type(obj).model_validate_json(wire), field).epoch_ns == expected.epoch_ns
    assert physical.as_command().as_of == first


@pytest.fixture
def quantity_scope():
    return CryptoQuantityScope(
        symbol="BINANCE.SPOT:BTCUSDT",
        order_type="LIMIT",
        source="synthetic",
        version="v1",
        required_filters=("lot",),
        event_time=EpochTimestamp(value=20, unit="ms"),
        cutoff=EpochTimestamp(value=10, unit="ms"),
    )


@pytest.fixture
def quantity_rule(quantity_scope):
    return CryptoQuantityRule(
        symbol=quantity_scope.symbol,
        order_type="LIMIT",
        unit="BTC",
        source=quantity_scope.source,
        version=quantity_scope.version,
        filter_id="lot",
        step="0.00001",
        effective_from=EpochTimestamp(value=0, unit="us"),
        effective_until=EpochTimestamp(value=100, unit="ms"),
        first_known=EpochTimestamp(value=5000, unit="us"),
    )


def test_crypto_quantity_uses_only_pinned_filters(quantity_scope, quantity_rule):
    quantity = CryptoQuantity(text="0.00003000", unit="BTC")
    v2 = quantity_rule.model_copy(update={"version": "v2", "step": "0.001"})
    result = check_crypto_quantity(quantity, (quantity_rule, v2), scope=quantity_scope)
    assert result.status == QuantityRuleStatus.VALID
    assert result.matched_rules == (quantity_rule,)
    assert type(result).model_validate_json(result.model_dump_json()) == result
    with pytest.raises(ValidationError, match="exactly one outcome"):
        type(result).model_validate(result.model_dump() | {"matched_rules": ()})
    with pytest.raises(ValidationError, match="selected quantity scope"):
        type(result).model_validate(result.model_dump() | {"matched_rules": (v2,)})

    v2_scope = quantity_scope.model_copy(update={"version": "v2"})
    invalid = check_crypto_quantity(quantity, (quantity_rule, v2), scope=v2_scope)
    assert invalid.status == QuantityRuleStatus.INVALID
    assert invalid.failed_filters == ("lot",)
    with pytest.raises(ValueError, match="valid rule evidence"):
        invalid.project()

    off_step = CryptoQuantity(text="0.000031", unit="BTC")
    assert check_crypto_quantity(off_step, (quantity_rule,), scope=quantity_scope).status == (
        QuantityRuleStatus.INVALID
    )
    conflict = quantity_rule.model_copy(update={"step": "0.00002"})
    for rules in ((quantity_rule, conflict, v2), (conflict, v2, quantity_rule)):
        unverified = check_crypto_quantity(quantity, rules, scope=quantity_scope)
        assert unverified.status == QuantityRuleStatus.UNVERIFIED
        assert unverified.ambiguous_filters == ("lot",)
        with pytest.raises(ValueError, match="valid rule evidence"):
            unverified.project()
    perpetual_scope = v2_scope.model_copy(update={"symbol": "BINANCE.LINEAR_PERP:BTCUSDT:USDT"})
    perpetual_rule = v2.model_copy(update={"symbol": perpetual_scope.symbol})
    assert check_crypto_quantity(quantity, (perpetual_rule,), scope=perpetual_scope).status == (
        QuantityRuleStatus.INVALID
    )


@pytest.mark.parametrize(
    "scope_changes, rule_changes",
    [
        ({"symbol": "BINANCE.LINEAR_PERP:BTCUSDT:USDT"}, {}),
        ({"order_type": "MARKET"}, {}),
        ({"source": "other"}, {}),
        ({"cutoff": EpochTimestamp(value=4999, unit="us")}, {}),
        ({"event_time": EpochTimestamp(value=100, unit="ms")}, {}),
        ({"event_time": EpochTimestamp(value=-1, unit="us")}, {}),
        ({}, {"unit": "contracts"}),
        ({}, {"first_known": None}),
    ],
)
def test_crypto_quantity_rejects_missing_rule_evidence(
    quantity_scope, quantity_rule, scope_changes, rule_changes
):
    verified = check_crypto_quantity(
        CryptoQuantity(text="0.00003", unit="BTC"),
        (quantity_rule.model_copy(update=rule_changes),),
        scope=quantity_scope.model_copy(update=scope_changes),
    )
    assert verified.status == QuantityRuleStatus.UNVERIFIED
    assert verified.missing_filters == ("lot",)


def test_crypto_quantity_requires_all_filters_and_exact_execution_projection(
    quantity_scope, quantity_rule
):
    both = quantity_scope.model_copy(
        update={"required_filters": ("lot", "general"), "cutoff": quantity_rule.first_known}
    )
    general = quantity_rule.model_copy(
        update={"filter_id": "general", "order_type": "ALL", "step": "0.00002"}
    )
    quantity = CryptoQuantity(text="0.00003000", unit="BTC")
    assert check_crypto_quantity(quantity, (quantity_rule,), scope=both).missing_filters == (
        "general",
    )
    assert check_crypto_quantity(quantity, (quantity_rule, general), scope=both).failed_filters == (
        "general",
    )
    assert (
        check_crypto_quantity(
            CryptoQuantity(text="0.00004000", unit="BTC"), (quantity_rule, general), scope=both
        ).status
        == QuantityRuleStatus.VALID
    )
    result = check_crypto_quantity(quantity, (quantity_rule,), scope=quantity_scope)
    assert result.source_quantity == quantity
    assert result.project().model_dump() == {"exact_quantity": "0.00003", "quantity": 0.00003}

    order = {
        "order_id": "o",
        "symbol": quantity_scope.symbol,
        "side": "BUY",
        "offset": "OPEN",
        "type": "LIMIT",
        "price": 99,
        "as_of": "2025-01-01T00:00:00Z",
    }
    report = {
        "report_id": "r",
        "order_id": "o",
        "kind": ExecutionReportKind.FILL,
        "gateway_id": "g",
        "venue_clock": "2025-01-01T00:00:00Z",
        "trading_day": "2025-01-01",
        "price": 99,
    }
    for model, fields in ((OrderCommand, order), (ExecutionReport, report)):
        values = fields | result.project().model_dump()
        assert model.model_validate(values).exact_quantity == "0.00003"
        with pytest.raises(ValidationError, match="canonical"):
            model.model_validate(values | {"exact_quantity": quantity.text})
        with pytest.raises(ValidationError, match="must match"):
            model.model_validate(values | {"quantity": 0.00004})


@pytest.mark.parametrize("text", ["NaN", "Infinity", "1e-5", "0", "-1", 0.00001, "0.1\n"])
def test_crypto_quantity_rejects_nonpositive_or_non_decimal_evidence(text, quantity_rule):
    with pytest.raises(ValidationError):
        CryptoQuantity.model_validate({"text": text, "unit": "BTC"})
    with pytest.raises(ValidationError):
        CryptoQuantityRule.model_validate(quantity_rule.model_dump() | {"step": text})


def test_crypto_quantity_does_not_depend_on_decimal_context(quantity_scope, quantity_rule):
    quantity = CryptoQuantity(text="123456789012345678901234567890.00003", unit="BTC")
    assert check_crypto_quantity(quantity, (quantity_rule,), scope=quantity_scope).status == (
        QuantityRuleStatus.VALID
    )


@pytest.mark.parametrize("text", ["1" + "0" * 309, "0." + "0" * 400 + "1"])
def test_crypto_quantity_rejects_float_overflow_and_underflow_to_zero(
    quantity_scope, quantity_rule, text
):
    result = check_crypto_quantity(
        CryptoQuantity(text=text, unit="BTC"),
        (quantity_rule.model_copy(update={"step": text}),),
        scope=quantity_scope,
    )
    assert not result.failed_filters
    assert result.source_quantity.text == text
    assert result.status == QuantityRuleStatus.INVALID
    assert type(result).model_validate_json(result.model_dump_json()) == result
    with pytest.raises(
        ValueError, match="quantity projection requires valid rule evidence: INVALID"
    ):
        result.project()


@pytest.mark.parametrize("value", [math.ulp(0.0), float_info.max])
def test_crypto_quantity_projects_finite_float_boundaries(quantity_scope, quantity_rule, value):
    text = format(Decimal.from_float(value), "f")
    result = check_crypto_quantity(
        CryptoQuantity(text=text, unit="BTC"),
        (quantity_rule.model_copy(update={"step": text}),),
        scope=quantity_scope,
    )
    assert result.status == QuantityRuleStatus.VALID
    assert result.project().quantity == value
    assert result.project().exact_quantity == text


def test_crypto_quantity_revalidates_copies_before_selecting_rules(quantity_scope, quantity_rule):
    quantity = CryptoQuantity(text="0.00003000", unit="BTC")
    invalid_clock = quantity_scope.cutoff.model_copy(update={"unit": "s"})
    for current, rules, scope, field in (
        (quantity.model_copy(update={"text": "-0.00003"}), (), quantity_scope, "text"),
        (
            quantity,
            (),
            quantity_scope.model_copy(update={"required_filters": ()}),
            "required_filters",
        ),
        (quantity, (), quantity_scope.model_copy(update={"cutoff": invalid_clock}), "cutoff"),
        (
            quantity,
            (quantity_rule.model_copy(update={"step": "-0.00001", "version": "v2"}),),
            quantity_scope,
            "step",
        ),
        (
            quantity,
            (quantity_rule.model_copy(update={"first_known": invalid_clock}),),
            quantity_scope,
            "first_known",
        ),
    ):
        with pytest.raises(ValidationError, match=field):
            check_crypto_quantity(current, iter(rules), scope=scope)


def test_crypto_quantity_check_validates_nested_inputs_in_each_constructor(
    quantity_scope, quantity_rule
):
    quantity = CryptoQuantity(text="0.00003000", unit="BTC")
    checked = check_crypto_quantity(quantity, [quantity_rule], scope=quantity_scope)
    known = CryptoQuantityCheck(**dict(checked))
    assert known == CryptoQuantityCheck.model_validate(known) == checked
    assert CryptoQuantityCheck.model_validate_json(known.model_dump_json()) == known
    assert known.project().quantity == 0.00003

    bad_clock = quantity_scope.cutoff.model_copy(update={"unit": "s"})
    for changes, field in (
        ({"source_quantity": quantity.model_copy(update={"text": "-1"})}, "source_quantity.text"),
        ({"matched_rules": (quantity_rule.model_copy(update={"step": "-0.00001"}),)}, "step"),
        ({"matched_rules": (quantity_rule.model_copy(update={"first_known": bad_clock}),)}, "unit"),
        (
            {
                "scope": quantity_scope.model_copy(update={"required_filters": ()}),
                "matched_rules": (),
            },
            "required_filters",
        ),
        ({"scope": quantity_scope.model_copy(update={"cutoff": bad_clock})}, "unit"),
    ):
        invalid = checked.model_copy(update=changes)
        with pytest.raises(ValidationError, match=field):
            CryptoQuantityCheck(**dict(invalid))
        with pytest.raises(ValidationError, match=field):
            CryptoQuantityCheck.model_validate(dict(invalid))
        with pytest.raises(ValidationError, match=field):
            CryptoQuantityCheck.model_validate(invalid)
        with pytest.raises(ValidationError, match=field):
            CryptoQuantityCheck.model_validate_json(invalid.model_dump_json(warnings=False))


@pytest.mark.parametrize("container", [list, tuple, iter, deque, frozenset])
@pytest.mark.parametrize("step", ["-0.00001", "0"])
def test_crypto_quantity_check_revalidates_every_rule_container(
    quantity_scope, quantity_rule, container, step
):
    quantity = CryptoQuantity(text="0.00003000", unit="BTC")
    checked = check_crypto_quantity(quantity, [quantity_rule], scope=quantity_scope)
    bad = quantity_rule.model_copy(update={"step": step})
    with pytest.raises(ValidationError, match=r"matched_rules.0.step"):
        CryptoQuantityCheck.model_validate(dict(checked) | {"matched_rules": container([bad])})


@pytest.mark.parametrize("container", [list, tuple, iter, deque, frozenset])
def test_crypto_quantity_check_keeps_valid_rule_order(quantity_scope, quantity_rule, container):
    scope = quantity_scope.model_copy(update={"required_filters": ("lot", "general")})
    general = quantity_rule.model_copy(update={"filter_id": "general"})
    quantity = CryptoQuantity(text="0.00003000", unit="BTC")
    checked = check_crypto_quantity(quantity, [quantity_rule, general], scope=scope)
    rules = (general, quantity_rule)
    expected = tuple(frozenset(rules)) if container is frozenset else rules
    result = CryptoQuantityCheck.model_validate(dict(checked) | {"matched_rules": container(rules)})
    assert result.matched_rules == expected
    assert result.status == QuantityRuleStatus.VALID
    assert result.project().quantity == 0.00003
    assert CryptoQuantityCheck.model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("value", ["lot", b"lot", bytearray(b"lot")])
def test_crypto_quantity_check_does_not_treat_text_as_a_filter_collection(
    quantity_scope, quantity_rule, value
):
    quantity = CryptoQuantity(text="0.00003000", unit="BTC")
    checked = check_crypto_quantity(quantity, [quantity_rule], scope=quantity_scope)
    with pytest.raises(ValidationError, match=r"scope.required_filters"):
        CryptoQuantityCheck.model_validate(
            dict(checked) | {"scope": dict(quantity_scope) | {"required_filters": value}}
        )


def test_crypto_quantity_check_revalidates_before_reading_status_or_projection(
    quantity_scope, quantity_rule
):
    quantity = CryptoQuantity(text="0.00003000", unit="BTC")
    checked = check_crypto_quantity(quantity, [quantity_rule], scope=quantity_scope)
    for changes, error in (
        ({"matched_rules": ()}, "one outcome"),
        ({"scope": quantity_scope.model_copy(update={"version": "v2"})}, "selected quantity scope"),
        ({"matched_rules": deque([quantity_rule.model_copy(update={"step": "0"})])}, "step"),
        ({"matched_rules": [quantity_rule.model_copy(update={"step": "-0.00001"})]}, "step"),
    ):
        invalid = checked.model_copy(update=changes)
        with pytest.raises(ValidationError, match=error):
            _ = invalid.status
        with pytest.raises(ValidationError, match=error):
            _ = invalid.failed_filters
        with pytest.raises(ValidationError, match=error):
            invalid.project()

    def once(visited):
        visited.append(quantity_rule.filter_id)
        yield quantity_rule

    for accessor, expected in (
        (lambda check: check.status, QuantityRuleStatus.VALID),
        (lambda check: check.project().quantity, 0.00003),
    ):
        visited = []
        copy = checked.model_copy(update={"matched_rules": once(visited)})
        assert accessor(copy) == expected
        assert visited == ["lot"]
