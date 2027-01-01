"""Immutable execution commands and gateway reports."""

import math
import re as _re
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    BeforeValidator,
    Field,
    SerializerFunctionWrapHandler,
    WrapSerializer,
    field_validator,
    model_validator,
)

from joseph_api.clock import EpochNanosecond
from joseph_api.market import _Dto


def _clock_input(value: object) -> object:
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    if isinstance(value, str):
        if _re.search(r"[.,][0-9]{7,}", value):
            raise ValueError("use the exact clock tag for submicrosecond timestamps")
        if _re.fullmatch(r"[+-]?[0-9]*[.,eE][0-9eE+-]*", value.strip()):
            raise ValueError("floating-point epoch clocks are unsupported")
        return value
    if isinstance(value, dict):
        if set(value) != {"type", "epoch_ns"} or value["type"] != "epoch_ns_v1":
            raise ValueError("invalid exact clock tag")
        number = value["epoch_ns"]
        if not isinstance(number, str) or not _re.fullmatch(r"(?:0|-?[1-9][0-9]*)", number):
            raise ValueError("epoch_ns must be a canonical decimal integer string")
        return EpochNanosecond(int(number))
    # Keep legacy date and integer inputs. Coercing arbitrary numeric or datetime
    # subclasses can discard precision before the wire serializer sees the clock.
    if type(value) not in (date, datetime, EpochNanosecond, int):
        raise ValueError("unsupported execution clock type")
    return value


def _clock_json(value: datetime, handler: SerializerFunctionWrapHandler) -> object:
    if type(value) is EpochNanosecond:
        return {"type": "epoch_ns_v1", "epoch_ns": str(value.epoch_ns)}
    if type(value) is not datetime:
        raise ValueError("unsupported execution clock type")
    return handler(value)


ExecutionClock = Annotated[
    datetime, BeforeValidator(_clock_input), WrapSerializer(_clock_json, when_used="json")
]

OrderSide = Literal["BUY", "SELL"]
OrderOffset = Literal["OPEN", "CLOSE", "CLOSE_TODAY", "CLOSE_YESTERDAY"]
OrderType = Literal["MARKET", "LIMIT"]


def _validate_exact_quantity(exact: str | None, quantity: float | None) -> None:
    if exact is None:
        return
    if not _re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]*[1-9])?", exact):
        raise ValueError("exact_quantity must be a canonical positive decimal")
    projection = float(exact)
    if not math.isfinite(projection) or projection <= 0 or projection != quantity:
        raise ValueError("exact_quantity must match the positive quantity projection")


class OrderCommand(_Dto):
    order_id: str = Field(min_length=1)
    symbol: str = Field(min_length=1)
    side: OrderSide
    offset: OrderOffset
    type: OrderType
    quantity: float | None = Field(
        default=None, gt=0, allow_inf_nan=False, exclude_if=lambda value: value is None
    )
    cash_budget: float | None = Field(
        default=None, gt=0, allow_inf_nan=False, exclude_if=lambda value: value is None
    )
    funding_order_ids: tuple[str, ...] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    exact_quantity: str | None = Field(default=None, exclude_if=lambda value: value is None)
    price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    as_of: ExecutionClock
    after: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_order_form(self) -> "OrderCommand":
        _validate_exact_quantity(self.exact_quantity, self.quantity)
        if (
            sum(
                value is not None
                for value in (self.quantity, self.cash_budget, self.funding_order_ids)
            )
            != 1
        ):
            raise ValueError("exactly one order form is required")
        if self.side != "BUY" and (
            self.cash_budget is not None or self.funding_order_ids is not None
        ):
            raise ValueError("amount orders require BUY")
        if self.funding_order_ids is not None and (
            not self.funding_order_ids or any(not order_id for order_id in self.funding_order_ids)
        ):
            raise ValueError("funding_order_ids must name orders")
        return self

    @field_validator("after")
    @classmethod
    def _after_names_orders(cls, after: tuple[str, ...]) -> tuple[str, ...]:
        if any(not order_id for order_id in after):
            raise ValueError("after names an empty order id")
        return after


class LogicalOrder(OrderCommand):
    decision_id: str = Field(min_length=1)
    leg: int = Field(ge=0)


class PhysicalOrder(OrderCommand):
    logical_order_id: str | None = Field(default=None, min_length=1)
    deadline: ExecutionClock | None = None

    def as_command(self) -> OrderCommand:
        return OrderCommand.model_validate(
            self.model_dump(exclude={"logical_order_id", "deadline"})
        )


def _missing_float(value: object) -> float:
    if value is None:
        return math.nan
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise ValueError("order book snapshot values must be numeric") from exc


def _finite_or_nan(value: float) -> float:
    if math.isinf(value):
        raise ValueError("order book snapshot values must be finite or NaN")
    return value


class OrderBookPosition(_Dto):
    symbol: str = Field(min_length=1)
    current_long: float = math.nan
    estimated_long: float = math.nan
    current_short: float = math.nan
    estimated_short: float = math.nan

    @field_validator(
        "current_long", "estimated_long", "current_short", "estimated_short", mode="before"
    )
    @classmethod
    def _missing_values(cls, value: object) -> float:
        return _missing_float(value)

    @field_validator(
        "current_long", "estimated_long", "current_short", "estimated_short", mode="after"
    )
    @classmethod
    def _finite_values(cls, value: float) -> float:
        return _finite_or_nan(value)


class OrderBookMargin(_Dto):
    account_id: str = Field(min_length=1)
    margin_current: float = math.nan
    margin_max: float = math.nan

    @field_validator("margin_current", "margin_max", mode="before")
    @classmethod
    def _missing_values(cls, value: object) -> float:
        return _missing_float(value)

    @field_validator("margin_current", "margin_max", mode="after")
    @classmethod
    def _finite_values(cls, value: float) -> float:
        return _finite_or_nan(value)


class OrderBookSnapshot(_Dto):
    positions: tuple[OrderBookPosition, ...] = ()
    margins: tuple[OrderBookMargin, ...] = ()


class ExecutionReportKind(StrEnum):
    RECEIVED = "received"
    PLACED = "placed"
    FILL = "fill"
    REJECT = "reject"
    CANCEL = "cancel"


class SyntheticFillMetadata(_Dto):
    method: Literal["greedy", "sample"]
    unmet_constraints: tuple[str, ...] = ()
    price_deviation_bps: float = Field(allow_inf_nan=False)
    review_warning: bool = False


class ExecutionReport(_Dto):
    report_id: str = Field(min_length=1)
    order_id: str = Field(min_length=1)
    kind: ExecutionReportKind
    gateway_id: str = Field(min_length=1)
    venue_clock: ExecutionClock
    reason: str | None = None
    price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    quantity: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    trading_day: date | None = None
    exact_quantity: str | None = Field(default=None, exclude_if=lambda value: value is None)
    terminal: bool | None = Field(default=None, strict=True, exclude_if=lambda value: value is None)
    fee: float | None = Field(
        default=None, ge=0, allow_inf_nan=False, exclude_if=lambda value: value is None
    )
    synthetic: SyntheticFillMetadata | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def validate_fill(self) -> "ExecutionReport":
        _validate_exact_quantity(self.exact_quantity, self.quantity)
        if self.kind is ExecutionReportKind.FILL:
            if self.price is None or self.quantity is None or self.trading_day is None:
                raise ValueError("fill requires price, quantity and trading_day")
            if not self.price > 0 or not self.quantity > 0:
                raise ValueError("fill price and quantity must be positive")
        elif any(
            value is not None
            for value in (
                self.price,
                self.quantity,
                self.trading_day,
                self.fee,
                self.synthetic,
                self.exact_quantity,
                self.terminal,
            )
        ):
            raise ValueError("only fill reports can include fill fields")
        return self
