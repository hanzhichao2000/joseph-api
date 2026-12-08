"""Immutable execution commands and gateway reports."""

from datetime import date, datetime
from enum import StrEnum
from typing import Literal

from pydantic import Field, field_validator, model_validator

from joseph_api.market import _Dto

OrderTiming = Literal["same_close", "next_open"]
OrderSide = Literal["BUY", "SELL"]
OrderOffset = Literal["OPEN", "CLOSE", "CLOSE_TODAY", "CLOSE_YESTERDAY"]
OrderType = Literal["MARKET", "LIMIT"]


class OrderCommand(_Dto):
    order_id: str = Field(min_length=1)
    symbol: str = Field(min_length=1)
    side: OrderSide
    offset: OrderOffset
    type: OrderType
    quantity: float = Field(gt=0, allow_inf_nan=False)
    price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    timing: OrderTiming
    as_of: datetime
    after: tuple[str, ...] = ()

    @field_validator("after")
    @classmethod
    def _after_names_orders(cls, after: tuple[str, ...]) -> tuple[str, ...]:
        if any(not order_id for order_id in after):
            raise ValueError("after names an empty order id")
        return after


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
    venue_clock: datetime
    reason: str | None = None
    price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    quantity: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    trading_day: date | None = None
    fee: float | None = Field(
        default=None, ge=0, allow_inf_nan=False, exclude_if=lambda value: value is None
    )
    synthetic: SyntheticFillMetadata | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def validate_fill(self) -> "ExecutionReport":
        if self.kind is ExecutionReportKind.FILL:
            if self.price is None or self.quantity is None or self.trading_day is None:
                raise ValueError("fill requires price, quantity and trading_day")
            if not self.price > 0 or not self.quantity > 0:
                raise ValueError("fill price and quantity must be positive")
        elif any(
            value is not None
            for value in (self.price, self.quantity, self.trading_day, self.fee, self.synthetic)
        ):
            raise ValueError("only fill reports can include fill fields")
        return self
