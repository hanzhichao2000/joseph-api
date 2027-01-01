"""Lossless crypto market observations and bounded trade projection."""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Literal, Self

from pydantic import StrictBool, model_validator

from joseph_api.crypto_evidence import (
    EpochTimestamp,
    ObservationClocks,
    SourceEvidence,
    SourceInterval,
    SourceRevisionPin,
    UtcWindow,
    _CryptoRecord,
    _DecimalText,
    _known_at,
    _NonnegativeDecimal,
    _PositiveDecimal,
    _RevalidatedCryptoRecord,
    _Text,
    _timestamp_microseconds,
    _UnsignedInt,
)
from joseph_api.enums import CryptoProduct
from joseph_api.instruments import CryptoInstrument


class _Observation(_CryptoRecord):
    instrument: CryptoInstrument
    source: SourceEvidence
    clocks: ObservationClocks

    def is_visible_at(self, cutoff: EpochTimestamp) -> bool:
        return self.clocks.is_visible_at(cutoff) and self.source.is_visible_at(cutoff)


class TradeAggressor(StrEnum):
    UNKNOWN = "UNKNOWN"
    BUY = "BUY"
    SELL = "SELL"

    @classmethod
    def from_buyer_maker(cls, buyer_maker: bool | None) -> Self:
        if buyer_maker is None:
            return cls.UNKNOWN
        return cls.SELL if buyer_maker else cls.BUY


class RawCryptoTrade(_CryptoRecord):
    """One individual venue execution, with price in quote per base."""

    kind: Literal["raw_trade"] = "raw_trade"
    instrument: CryptoInstrument
    trade_id: _Text
    trade_time: EpochTimestamp
    price: _PositiveDecimal
    base_quantity: _PositiveDecimal
    quote_quantity: _PositiveDecimal | None = None
    aggressor: TradeAggressor = TradeAggressor.UNKNOWN

    @property
    def key(self) -> tuple[str, str]:
        return self.instrument.symbol, self.trade_id


@dataclass(frozen=True)
class _VisibleTradeFields:
    trade_time: EpochTimestamp | None
    price: str | None
    base_quantity: str | None
    quote_quantity: str | None
    aggressor: TradeAggressor

    @property
    def complete(self) -> bool:
        return (
            self.trade_time is not None
            and self.price is not None
            and self.base_quantity is not None
        )

    def as_trade(self, original: RawCryptoTrade) -> RawCryptoTrade:
        if not self.complete:
            raise ValueError("a projected trade requires visible time, price and base quantity")
        return original.model_copy(
            update={
                "trade_time": self.trade_time,
                "price": self.price,
                "base_quantity": self.base_quantity,
                "quote_quantity": self.quote_quantity,
                "aggressor": self.aggressor,
            }
        )

    def merge(self, current: "_VisibleTradeFields") -> "_VisibleTradeFields":
        # Keep the finest clock so a coarse match cannot conceal a later precise conflict.
        time = self.trade_time
        if time is None or (current.trade_time is not None and current.trade_time.unit == "us"):
            time = current.trade_time
        return _VisibleTradeFields(
            trade_time=time,
            price=self.price or current.price,
            base_quantity=self.base_quantity or current.base_quantity,
            quote_quantity=self.quote_quantity or current.quote_quantity,
            aggressor=current.aggressor
            if self.aggressor == TradeAggressor.UNKNOWN
            else self.aggressor,
        )


def _validate_trade_cutoff(cutoff: EpochTimestamp) -> EpochTimestamp:
    if not isinstance(cutoff, EpochTimestamp):
        raise TypeError("cutoff must be an EpochTimestamp")
    return EpochTimestamp.model_validate(dict(cutoff))


class TradeDelivery(_RevalidatedCryptoRecord):
    """Original execution evidence from one row or message."""

    trade: RawCryptoTrade
    source: SourceEvidence
    clocks: ObservationClocks
    trade_time_first_known: EpochTimestamp | None = None
    price_first_known: EpochTimestamp | None = None
    base_quantity_first_known: EpochTimestamp | None = None
    quote_quantity_first_known: EpochTimestamp | None = None
    aggressor_first_known: EpochTimestamp | None = None

    @model_validator(mode="after")
    def _check_optional_evidence(self) -> Self:
        if self.quote_quantity_first_known is not None and self.trade.quote_quantity is None:
            raise ValueError("quote availability requires a source quote quantity")
        if (
            self.aggressor_first_known is not None
            and self.trade.aggressor == TradeAggressor.UNKNOWN
        ):
            raise ValueError("aggressor availability requires a known source aggressor")
        return self

    def visible_trade_at(self, cutoff: EpochTimestamp) -> RawCryptoTrade | None:
        """Expose one delivery's trade when all required fields are independently visible."""
        cutoff = _validate_trade_cutoff(cutoff)
        delivery = type(self).model_validate(self)
        fields = delivery._visible_fields_at(cutoff)
        if fields is None or not fields.complete:
            return None
        return fields.as_trade(delivery.trade)

    def _visible_fields_at(self, cutoff: EpochTimestamp) -> _VisibleTradeFields | None:
        if not self.clocks.is_visible_at(cutoff) or not self.source.is_visible_at(cutoff):
            return None
        trade = self.trade
        fields = _VisibleTradeFields(
            trade_time=trade.trade_time if _known_at(self.trade_time_first_known, cutoff) else None,
            price=trade.price if _known_at(self.price_first_known, cutoff) else None,
            base_quantity=trade.base_quantity
            if _known_at(self.base_quantity_first_known, cutoff)
            else None,
            quote_quantity=trade.quote_quantity
            if _known_at(self.quote_quantity_first_known, cutoff)
            else None,
            aggressor=trade.aggressor
            if _known_at(self.aggressor_first_known, cutoff)
            else TradeAggressor.UNKNOWN,
        )
        if not any(
            (fields.trade_time, fields.price, fields.base_quantity, fields.quote_quantity)
        ) and (fields.aggressor == TradeAggressor.UNKNOWN):
            return None
        return fields


class CryptoTradeExecution(_RevalidatedCryptoRecord):
    """One execution derived from compatible delivery evidence at a declared replay cut."""

    trade: RawCryptoTrade
    deliveries: tuple[TradeDelivery, ...]
    cutoff: EpochTimestamp
    pin: SourceRevisionPin | None = None

    @model_validator(mode="after")
    def _check_replay(self) -> Self:
        if not self.deliveries:
            raise ValueError("a projected execution requires at least one delivery")
        if any(delivery.trade.key != self.trade.key for delivery in self.deliveries):
            raise ValueError("each delivery key must match its projected execution key")
        groups, conflicts = _replay_trades(self.deliveries, cutoff=self.cutoff, pin=self.pin)
        if conflicts or len(groups) != 1 or tuple(groups[0].deliveries) != self.deliveries:
            raise ValueError(
                "execution requires complete, compatible delivery evidence at its cutoff and pin"
            )
        if self.trade != groups[0].projected_trade():
            raise ValueError("execution fields must match the replay of its delivery evidence")
        return self


class TradeConflictReason(StrEnum):
    TRADE_TIME = "trade_time"
    PRICE = "price"
    BASE_QUANTITY = "base_quantity"
    QUOTE_QUANTITY = "quote_quantity"
    AGGRESSOR = "aggressor"


class CryptoTradeConflict(_CryptoRecord):
    """A rejected delivery and the fields in conflict with accepted evidence."""

    delivery: TradeDelivery
    fields: tuple[TradeConflictReason, ...]


class CryptoTradeProjection(_RevalidatedCryptoRecord):
    """A replay with the ordered input evidence and the cutoff and pin used to evaluate it."""

    cutoff: EpochTimestamp
    pin: SourceRevisionPin | None = None
    deliveries: tuple[TradeDelivery, ...]
    executions: tuple[CryptoTradeExecution, ...]
    conflicts: tuple[CryptoTradeConflict, ...]

    @model_validator(mode="after")
    def _check_replay(self) -> Self:
        if len({item.trade.key for item in self.executions}) != len(self.executions):
            raise ValueError("projected execution keys must be unique")
        groups, conflicts = _replay_trades(self.deliveries, cutoff=self.cutoff, pin=self.pin)
        if len(groups) != len(self.executions):
            raise ValueError("projected executions must match the ordered delivery replay")
        for execution, group in zip(self.executions, groups, strict=True):
            if execution.cutoff != self.cutoff or execution.pin != self.pin:
                raise ValueError("execution cutoff and pin must match the projection")
            if execution.trade != group.projected_trade() or execution.deliveries != tuple(
                group.deliveries
            ):
                raise ValueError("projected executions must match the ordered delivery replay")
        if self.conflicts != conflicts:
            raise ValueError("projected conflicts must match the ordered delivery replay")
        return self


@dataclass
class _TradeGroup:
    fields: _VisibleTradeFields
    reference_trade: RawCryptoTrade
    deliveries: list[TradeDelivery]

    def projected_trade(self) -> RawCryptoTrade:
        return self.fields.as_trade(self.reference_trade)


def _decimal_conflict(prior: str | None, current: str | None) -> bool:
    return prior is not None and current is not None and Decimal(prior) != Decimal(current)


def _conflicting_fields(
    prior: _VisibleTradeFields, current: _VisibleTradeFields
) -> tuple[TradeConflictReason, ...]:
    fields = []
    if (
        prior.trade_time is not None
        and current.trade_time is not None
        and not prior.trade_time.agrees_with(current.trade_time)
    ):
        fields.append(TradeConflictReason.TRADE_TIME)
    if _decimal_conflict(prior.price, current.price):
        fields.append(TradeConflictReason.PRICE)
    if _decimal_conflict(prior.base_quantity, current.base_quantity):
        fields.append(TradeConflictReason.BASE_QUANTITY)
    if _decimal_conflict(prior.quote_quantity, current.quote_quantity):
        fields.append(TradeConflictReason.QUOTE_QUANTITY)
    if (
        prior.aggressor != TradeAggressor.UNKNOWN
        and current.aggressor != TradeAggressor.UNKNOWN
        and prior.aggressor != current.aggressor
    ):
        fields.append(TradeConflictReason.AGGRESSOR)
    return tuple(fields)


def _replay_trades(
    deliveries: tuple[TradeDelivery, ...],
    *,
    cutoff: EpochTimestamp,
    pin: SourceRevisionPin | None,
) -> tuple[tuple[_TradeGroup, ...], tuple[CryptoTradeConflict, ...]]:
    groups: dict[tuple[str, str], _TradeGroup] = {}
    conflicts: list[CryptoTradeConflict] = []
    for delivery in deliveries:
        if pin is None:
            if delivery.source.source_revision is not None:
                continue
        elif not pin.matches(delivery.source):
            continue
        fields = delivery._visible_fields_at(cutoff)
        if fields is None:
            continue
        key = delivery.trade.key
        group = groups.get(key)
        if group is None:
            groups[key] = _TradeGroup(fields, delivery.trade, [delivery])
            continue
        disputed = _conflicting_fields(group.fields, fields)
        if disputed:
            conflicts.append(CryptoTradeConflict(delivery=delivery, fields=disputed))
        else:
            group.fields = group.fields.merge(fields)
            group.deliveries.append(delivery)

    return tuple(group for group in groups.values() if group.fields.complete), tuple(conflicts)


def project_crypto_trades(
    deliveries: Iterable[TradeDelivery],
    *,
    cutoff: EpochTimestamp,
    pin: SourceRevisionPin | None = None,
) -> CryptoTradeProjection:
    """Replay visible evidence in delivery order and count complete executions."""
    cutoff = _validate_trade_cutoff(cutoff)
    if pin is not None:
        if not isinstance(pin, SourceRevisionPin):
            raise TypeError("pin must be a SourceRevisionPin or None")
        pin = SourceRevisionPin.model_validate(dict(pin))

    ordered_deliveries = tuple(TradeDelivery.model_validate(delivery) for delivery in deliveries)
    groups, conflicts = _replay_trades(ordered_deliveries, cutoff=cutoff, pin=pin)
    # These results come directly from the replay used by the public validators.
    # Construct them without replaying the same evidence again.
    executions = tuple(
        CryptoTradeExecution.model_construct(
            trade=group.projected_trade(),
            deliveries=tuple(group.deliveries),
            cutoff=cutoff,
            pin=pin,
        )
        for group in groups
    )
    return CryptoTradeProjection.model_construct(
        cutoff=cutoff,
        pin=pin,
        deliveries=ordered_deliveries,
        executions=executions,
        conflicts=conflicts,
    )


class CandleFieldClock(_CryptoRecord):
    """Independently observed first-known time of a candle field."""

    field: Literal[
        "open",
        "high",
        "low",
        "close",
        "base_volume",
        "quote_volume",
        "trade_count",
        "taker_buy_base_volume",
        "taker_buy_quote_volume",
        "finality",
        "index_reference",
    ]
    first_known: EpochTimestamp | None


class _Candle(_Observation):
    interval: SourceInterval
    window: UtcWindow
    open: _PositiveDecimal
    high: _PositiveDecimal
    low: _PositiveDecimal
    close: _PositiveDecimal
    field_clocks: tuple[CandleFieldClock, ...] = ()

    def _required_clock_fields(self) -> frozenset[str]:
        return frozenset(("open", "high", "low", "close"))

    def _window_ended_at(self, cutoff: EpochTimestamp) -> bool:
        return self.window.end_microseconds <= _timestamp_microseconds(cutoff)

    @model_validator(mode="after")
    def _check_candle(self) -> Self:
        start = self.window.start.microseconds
        duration = self.interval.microseconds
        if start % duration or self.window.end_microseconds - start != duration:
            raise ValueError("candle must cover one aligned UTC interval")
        low, high = Decimal(self.low), Decimal(self.high)
        if not (low <= Decimal(self.open) <= high and low <= Decimal(self.close) <= high):
            raise ValueError("candle open and close must lie within low and high")
        fields = {clock.field for clock in self.field_clocks}
        if len(fields) != len(self.field_clocks):
            raise ValueError("candle field clocks must be unique")
        for field in fields:
            attribute = "closed" if field == "finality" else field
            if getattr(self, attribute, None) is None:
                raise ValueError(f"candle field clock has no corresponding evidence: {field}")
        return self

    def is_visible_at(self, cutoff: EpochTimestamp) -> bool:
        if not super().is_visible_at(cutoff):
            return False
        visible = {
            clock.field for clock in self.field_clocks if _known_at(clock.first_known, cutoff)
        }
        return self._required_clock_fields().issubset(visible)


class _SpotCandle(_Candle):
    closed: StrictBool | None = None
    base_volume: _NonnegativeDecimal

    def _required_clock_fields(self) -> frozenset[str]:
        return super()._required_clock_fields() | {"base_volume", "finality"}

    def is_visible_at(self, cutoff: EpochTimestamp) -> bool:
        return super().is_visible_at(cutoff) and self.closed is not None

    def _has_closed_at(self, cutoff: EpochTimestamp) -> bool:
        return self._window_ended_at(cutoff) and self.closed is True


class SpotClosedMinute(_SpotCandle):
    """Closed spot trade minute with all nine reconciliation fields."""

    kind: Literal["spot_closed_minute"] = "spot_closed_minute"
    quote_volume: _NonnegativeDecimal
    trade_count: _UnsignedInt
    taker_buy_base_volume: _NonnegativeDecimal
    taker_buy_quote_volume: _NonnegativeDecimal

    @model_validator(mode="after")
    def _check_spot_minute(self) -> Self:
        if self.closed is False:
            raise ValueError("a provisional update cannot supply a closed spot minute")
        if (
            self.instrument.product != CryptoProduct.SPOT
            or self.interval.microseconds != 60_000_000
        ):
            raise ValueError("closed spot minute requires a spot route and one-minute interval")
        if Decimal(self.taker_buy_base_volume) > Decimal(self.base_volume) or Decimal(
            self.taker_buy_quote_volume
        ) > Decimal(self.quote_volume):
            raise ValueError("taker-buy volume must not exceed total volume")
        return self

    def _required_clock_fields(self) -> frozenset[str]:
        return super()._required_clock_fields() | {
            "quote_volume",
            "trade_count",
            "taker_buy_base_volume",
            "taker_buy_quote_volume",
        }

    def is_visible_at(self, cutoff: EpochTimestamp) -> bool:
        """Check that the closed minute and every required field are known by the cutoff."""
        return self._has_closed_at(cutoff) and super().is_visible_at(cutoff)


class SpotCandleUpdate(_SpotCandle):
    """Spot OHLCV update preserving the delivered finality flag."""

    kind: Literal["spot_candle_update"] = "spot_candle_update"

    @model_validator(mode="after")
    def _check_spot(self) -> Self:
        if self.instrument.product != CryptoProduct.SPOT:
            raise ValueError("spot candle update requires a spot route")
        return self

    def is_closed_at(self, cutoff: EpochTimestamp) -> bool:
        """Check whether this update establishes an eligible close."""
        return self._has_closed_at(cutoff) and self.is_visible_at(cutoff)


class PerpetualPriceRole(StrEnum):
    TRADE = "trade"
    MARK = "mark"
    INDEX = "index"


class PerpetualPriceCandle(_Candle):
    """Closed price candle with an explicit perpetual series role."""

    kind: Literal["perpetual_price_candle"] = "perpetual_price_candle"
    role: PerpetualPriceRole
    base_volume: _NonnegativeDecimal | None = None
    index_reference: _Text | None = None

    def _required_clock_fields(self) -> frozenset[str]:
        required = super()._required_clock_fields()
        if self.role == PerpetualPriceRole.TRADE:
            return required | {"base_volume"}
        if self.role == PerpetualPriceRole.INDEX:
            return required | {"index_reference"}
        return required

    def is_visible_at(self, cutoff: EpochTimestamp) -> bool:
        """Check the closed window and the role's independently known fields."""
        return self._window_ended_at(cutoff) and super().is_visible_at(cutoff)

    @model_validator(mode="after")
    def _check_role_fields(self) -> Self:
        if self.instrument.product != CryptoProduct.LINEAR_PERP:
            raise ValueError("perpetual price candle requires a linear perpetual route")
        if (self.role == PerpetualPriceRole.TRADE) != (self.base_volume is not None):
            raise ValueError("only a trade candle carries traded base volume, which is required")
        if (self.role == PerpetualPriceRole.INDEX) != (self.index_reference is not None):
            raise ValueError("only an index candle carries an index reference, which is required")
        return self


class PublishedFundingRate(_Observation):
    """Exact signed fractional funding rate for an actual event."""

    kind: Literal["published_funding_rate"] = "published_funding_rate"
    rate: _DecimalText
    interval: SourceInterval
    event_time: EpochTimestamp

    @model_validator(mode="after")
    def _check_product(self) -> Self:
        if self.instrument.product != CryptoProduct.LINEAR_PERP:
            raise ValueError("published funding requires a linear perpetual route")
        return self
