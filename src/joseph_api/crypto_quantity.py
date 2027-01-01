"""Validate source quantities using exact, pinned rule evidence."""

from collections.abc import Iterable
from decimal import Decimal
from enum import StrEnum
from math import isfinite
from typing import Annotated, Literal, Self

from pydantic import Field, field_validator, model_validator

from joseph_api.crypto_evidence import (
    EpochTimestamp,
    _CryptoRecord,
    _known_at,
    _PositiveDecimal,
    _record_fields,
    _RevalidatedCryptoRecord,
    _Text,
)
from joseph_api.execution import OrderType, _validate_exact_quantity
from joseph_api.symbol_utils import _validate_crypto_route


class CryptoQuantity(_CryptoRecord):
    """Quantity and its original unit and decimal scale."""

    text: _PositiveDecimal
    unit: _Text


class CryptoQuantityRule(_CryptoRecord):
    """Evidence for one venue quantity filter and rule version."""

    symbol: _Text
    order_type: Literal["LIMIT", "MARKET", "ALL"]
    unit: _Text
    source: _Text
    version: _Text
    filter_id: _Text
    step: _PositiveDecimal
    effective_from: EpochTimestamp
    effective_until: EpochTimestamp | None = None
    first_known: EpochTimestamp | None = None

    _validate_symbol = field_validator("symbol")(_validate_crypto_route)

    @model_validator(mode="after")
    def _check_effective_window(self) -> Self:
        if (
            self.effective_until is not None
            and self.effective_until.microseconds <= self.effective_from.microseconds
        ):
            raise ValueError("rule effective interval must be positive")
        return self


class CryptoQuantityScope(_CryptoRecord):
    """Explicit pin, filter requirements, event clock and decision cutoff."""

    symbol: _Text
    order_type: OrderType
    source: _Text
    version: _Text
    required_filters: Annotated[tuple[_Text, ...], Field(min_length=1)]
    event_time: EpochTimestamp
    cutoff: EpochTimestamp

    _validate_symbol = field_validator("symbol")(_validate_crypto_route)

    @field_validator("required_filters")
    @classmethod
    def _check_filters(cls, filters: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(filters)) != len(filters):
            raise ValueError("required filter IDs must be unique")
        return filters


class QuantityRuleStatus(StrEnum):
    VALID = "VALID"
    INVALID = "INVALID"
    UNVERIFIED = "UNVERIFIED"


def _applies(
    rule: CryptoQuantityRule, quantity: CryptoQuantity, scope: CryptoQuantityScope
) -> bool:
    event = scope.event_time.microseconds
    return (
        rule.symbol == scope.symbol
        and rule.source == scope.source
        and rule.version == scope.version
        and rule.order_type in ("ALL", scope.order_type)
        and rule.unit == quantity.unit
        and rule.filter_id in scope.required_filters
        and rule.effective_from.microseconds <= event
        and (rule.effective_until is None or event < rule.effective_until.microseconds)
        and _known_at(rule.first_known, scope.cutoff)
    )


class ExactQuantityProjection(_CryptoRecord):
    """Validated pair for the existing execution quantity fields."""

    exact_quantity: _Text
    quantity: Annotated[float, Field(strict=True, gt=0)]

    @model_validator(mode="after")
    def _check_projection(self) -> Self:
        _validate_exact_quantity(self.exact_quantity, self.quantity)
        return self


class CryptoQuantityCheck(_RevalidatedCryptoRecord):
    """Result for the supplied evidence only, with filter-level diagnostics."""

    source_quantity: CryptoQuantity
    scope: CryptoQuantityScope
    matched_rules: tuple[CryptoQuantityRule, ...]
    missing_filters: tuple[_Text, ...]
    ambiguous_filters: tuple[_Text, ...]

    @model_validator(mode="after")
    def _check_filter_evidence(self) -> Self:
        reported = (
            *(rule.filter_id for rule in self.matched_rules),
            *self.missing_filters,
            *self.ambiguous_filters,
        )
        unique_reported = set(reported)
        if len(reported) != len(unique_reported) or unique_reported != set(
            self.scope.required_filters
        ):
            raise ValueError("each required filter must have exactly one outcome")
        if any(not _applies(rule, self.source_quantity, self.scope) for rule in self.matched_rules):
            raise ValueError("matched rules must satisfy the selected quantity scope")
        return self

    @property
    def failed_filters(self) -> tuple[str, ...]:
        return type(self).model_validate(self)._failed_filters()

    def _failed_filters(self) -> tuple[str, ...]:
        numerator, denominator = Decimal(self.source_quantity.text).as_integer_ratio()
        failed = []
        for rule in self.matched_rules:
            step_numerator, step_denominator = Decimal(rule.step).as_integer_ratio()
            if (numerator * step_denominator) % (step_numerator * denominator):
                failed.append(rule.filter_id)
        return tuple(failed)

    @property
    def status(self) -> QuantityRuleStatus:
        return type(self).model_validate(self)._status()

    def _status(self) -> QuantityRuleStatus:
        projected = float(self.source_quantity.text)
        if not isfinite(projected) or projected <= 0 or self._failed_filters():
            return QuantityRuleStatus.INVALID
        if self.missing_filters or self.ambiguous_filters:
            return QuantityRuleStatus.UNVERIFIED
        return QuantityRuleStatus.VALID

    def project(self) -> ExactQuantityProjection:
        """Project a verified quantity using the execution DTO's canonical format."""
        verified = type(self).model_validate(self)
        status = verified._status()
        if status != QuantityRuleStatus.VALID:
            raise ValueError(f"quantity projection requires valid rule evidence: {status}")
        text = format(Decimal(verified.source_quantity.text), "f")
        canonical = text.rstrip("0").rstrip(".") if "." in text else text
        return ExactQuantityProjection(exact_quantity=canonical, quantity=float(canonical))


def check_crypto_quantity(
    quantity: CryptoQuantity,
    rules: Iterable[CryptoQuantityRule],
    *,
    scope: CryptoQuantityScope,
) -> CryptoQuantityCheck:
    """Evaluate every required filter without rounding or using other versions' rules."""
    quantity = CryptoQuantity.model_validate(_record_fields(quantity))
    scope = CryptoQuantityScope.model_validate(_record_fields(scope))
    by_filter: dict[str, list[CryptoQuantityRule]] = {name: [] for name in scope.required_filters}
    for rule in rules:
        rule = CryptoQuantityRule.model_validate(_record_fields(rule))
        if _applies(rule, quantity, scope):
            by_filter[rule.filter_id].append(rule)

    matched = []
    missing = []
    ambiguous = []
    for filter_id, applicable in by_filter.items():
        if not applicable:
            missing.append(filter_id)
        elif len(applicable) != 1:
            ambiguous.append(filter_id)
        else:
            matched.append(applicable[0])

    return CryptoQuantityCheck(
        source_quantity=quantity,
        scope=scope,
        matched_rules=tuple(matched),
        missing_filters=tuple(missing),
        ambiguous_filters=tuple(ambiguous),
    )
