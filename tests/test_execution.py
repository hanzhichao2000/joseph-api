import json
import math
from datetime import date, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from joseph_api import (
    ExecutionReport,
    ExecutionReportKind,
    LogicalOrder,
    OrderBookMargin,
    OrderBookPosition,
    OrderBookSnapshot,
    OrderCommand,
    PhysicalOrder,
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
