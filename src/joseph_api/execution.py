"""Immutable execution commands and gateway reports."""

from datetime import date as _date
from datetime import datetime as _datetime
from enum import StrEnum as _StrEnum
from typing import Literal as _Literal

from pydantic import Field as _Field
from pydantic import model_validator as _model_validator

from joseph_api.market import _Dto

OrderTiming = _Literal["same_close", "next_open"]
OrderSide = _Literal["BUY", "SELL"]
OrderOffset = _Literal["OPEN", "CLOSE", "CLOSE_TODAY", "CLOSE_YESTERDAY"]
OrderType = _Literal["MARKET", "LIMIT"]


class OrderCommand(_Dto):
    order_id: str = _Field(min_length=1)
    symbol: str = _Field(min_length=1)
    side: OrderSide
    offset: OrderOffset
    type: OrderType
    quantity: float = _Field(gt=0)
    price: float | None = _Field(default=None, gt=0)
    timing: OrderTiming
    as_of: _datetime
    after: tuple[str, ...] = ()


class ExecutionReportKind(_StrEnum):
    RECEIVED = "received"
    PLACED = "placed"
    FILL = "fill"
    REJECT = "reject"
    CANCEL = "cancel"


class ExecutionReport(_Dto):
    report_id: str
    order_id: str
    kind: ExecutionReportKind
    gateway_id: str
    venue_clock: _datetime
    reason: str | None = None
    price: float | None = None
    quantity: float | None = None
    trading_day: _date | None = None

    @_model_validator(mode="after")
    def validate_fill(self) -> "ExecutionReport":
        fields = (self.price, self.quantity, self.trading_day)
        if self.kind is ExecutionReportKind.FILL:
            if any(value is None for value in fields):
                raise ValueError("fill requires price, quantity and trading_day")
        elif any(value is not None for value in fields):
            raise ValueError("only fill reports can include price, quantity or trading_day")
        return self
