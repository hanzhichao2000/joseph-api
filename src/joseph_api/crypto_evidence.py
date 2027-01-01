"""Exact source evidence and UTC clocks for crypto market records."""

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal, Self, cast

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    StrictInt,
    StrictStr,
    model_validator,
)

from joseph_api.revisions import RevisionRecord

_Text = Annotated[StrictStr, Field(pattern=r"\S")]
_UnsignedInt = Annotated[StrictInt, Field(ge=0)]
_DecimalText = Annotated[StrictStr, Field(pattern=r"^[+-]?[0-9]+(\.[0-9]+)?$")]
_Digest = Annotated[StrictStr, Field(pattern=r"^[0-9a-fA-F]{64}$")]

_MIN_US = -(2**63)
_MAX_US = 2**63 - 1
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_TIMESTAMP_SCALES = {"us": 1, "ms": 1_000}
_INTERVAL_SCALES = {
    **_TIMESTAMP_SCALES,
    "s": 1_000_000,
    "m": 60_000_000,
    "h": 3_600_000_000,
    "d": 86_400_000_000,
}


def _positive(text: str) -> str:
    if Decimal(text) <= 0:
        raise ValueError("decimal value must be positive")
    return text


def _nonnegative(text: str) -> str:
    if Decimal(text) < 0:
        raise ValueError("decimal value must be nonnegative")
    return text


_PositiveDecimal = Annotated[_DecimalText, AfterValidator(_positive)]
_NonnegativeDecimal = Annotated[_DecimalText, AfterValidator(_nonnegative)]


class _CryptoRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


def _record_fields(value: object) -> object:
    """Expose raw fields for validation of an existing record and each nested record."""
    if isinstance(value, BaseModel):
        value = dict(value)
    if isinstance(value, Mapping):
        return {key: _record_fields(item) for key, item in value.items()}
    if not isinstance(value, (str, bytes, bytearray)) and (
        isinstance(value, Iterable) or hasattr(type(value), "__getitem__")
    ):
        return tuple(_record_fields(item) for item in cast(Iterable[object], value))
    return value


class _RevalidatedCryptoRecord(_CryptoRecord):
    """Validate nested record fields even when inputs are existing model instances."""

    @model_validator(mode="wrap")
    @classmethod
    def _revalidate_fields(cls, value: object, handler: ModelWrapValidatorHandler[Self]) -> Self:
        return handler(_record_fields(value))


class EpochTimestamp(_CryptoRecord):
    """Original signed Unix epoch timestamp and declared precision."""

    value: StrictInt
    unit: Literal["ms", "us"]

    @model_validator(mode="after")
    def _check_range(self) -> Self:
        _timestamp_microseconds(self)
        return self

    @property
    def microseconds(self) -> int:
        return _timestamp_microseconds(self)

    def exclusive_end_microseconds(self) -> int:
        """Advance by one original tick for an inclusive source close."""
        return _timestamp_microseconds(self, exclusive=True)

    def to_datetime(self) -> datetime:
        """Convert exactly to an aware UTC datetime within Python's calendar range."""
        return _EPOCH + timedelta(microseconds=self.microseconds)

    def agrees_with(self, other: "EpochTimestamp") -> bool:
        """Compare times in their common, coarser source precision."""
        left = _timestamp_microseconds(self)
        right = _timestamp_microseconds(other)
        scale = max(_TIMESTAMP_SCALES[self.unit], _TIMESTAMP_SCALES[other.unit])
        return left // scale == right // scale


def _timestamp_microseconds(timestamp: EpochTimestamp, *, exclusive: bool = False) -> int:
    """Validate an absolute clock before using it in timestamp arithmetic."""
    if not isinstance(timestamp, EpochTimestamp):
        raise TypeError("expected an EpochTimestamp")
    if timestamp.unit not in ("us", "ms"):
        raise ValueError("timestamp unit must be 'us' or 'ms'")
    if type(timestamp.value) is not int:
        raise ValueError("timestamp value must be an integer")
    scale = _TIMESTAMP_SCALES[timestamp.unit]
    result = timestamp.value * scale
    if not _MIN_US <= result <= _MAX_US:
        raise ValueError("timestamp exceeds the signed 64-bit microsecond range")
    if exclusive:
        result += scale
        if result > _MAX_US:
            raise OverflowError("exclusive close exceeds the signed 64-bit microsecond range")
    return result


class UtcWindow(_CryptoRecord):
    """Original bounds viewed as a nonempty half-open UTC window."""

    start: EpochTimestamp
    end: EpochTimestamp
    end_inclusive: Annotated[bool, Field(strict=True)] = False

    @model_validator(mode="after")
    def _check_bounds(self) -> Self:
        try:
            exclusive_end = self.end_microseconds
        except OverflowError as error:
            raise ValueError(str(error)) from error
        if _timestamp_microseconds(self.start) >= exclusive_end:
            raise ValueError("window must have a positive duration")
        return self

    @property
    def end_microseconds(self) -> int:
        return _timestamp_microseconds(self.end, exclusive=self.end_inclusive)

    def contains(self, timestamp: EpochTimestamp) -> bool:
        point = _timestamp_microseconds(timestamp)
        start = _timestamp_microseconds(self.start)
        end = self.end_microseconds
        return start <= point < end


class SourceInterval(_CryptoRecord):
    """Positive source duration retaining its original unit."""

    value: Annotated[StrictInt, Field(gt=0)]
    unit: Literal["us", "ms", "s", "m", "h", "d"]

    @property
    def microseconds(self) -> int:
        return self.value * _INTERVAL_SCALES[self.unit]


def _known_at(first_known: EpochTimestamp | None, cutoff: EpochTimestamp) -> bool:
    cutoff_us = _timestamp_microseconds(cutoff)
    return first_known is not None and _timestamp_microseconds(first_known) <= cutoff_us


class ObservationClocks(_CryptoRecord):
    """Clocks of a delivery, independent of the execution or funding event time."""

    venue_event: EpochTimestamp | None = None
    receipt: EpochTimestamp | None = None
    first_known: EpochTimestamp | None = None

    def is_visible_at(self, cutoff: EpochTimestamp) -> bool:
        return _known_at(self.first_known, cutoff)


class ArchiveLocator(_CryptoRecord):
    kind: Literal["archive"] = "archive"
    partition: _Text
    file_sha256: _Digest
    row: _UnsignedInt


class RestLocator(_CryptoRecord):
    kind: Literal["rest"] = "rest"
    request_id: _Text
    row: _UnsignedInt


class StreamLocator(_CryptoRecord):
    kind: Literal["stream"] = "stream"
    session_id: _Text
    position: _UnsignedInt


class SourceEvidence(_CryptoRecord):
    """Original source locator and revision, with an optional publication binding."""

    source: _Text
    dataset: _Text
    locator: Annotated[ArchiveLocator | RestLocator | StreamLocator, Field(discriminator="kind")]
    source_revision: _Text | None = None
    revision_first_known: EpochTimestamp | None = None
    publication: RevisionRecord | None = None

    @model_validator(mode="after")
    def _check_revision(self) -> Self:
        if self.source_revision is None and (
            isinstance(self.locator, ArchiveLocator) or self.revision_first_known is not None
        ):
            raise ValueError("archive or revision timing evidence requires a source revision")
        return self

    def is_visible_at(self, cutoff: EpochTimestamp) -> bool:
        """Check revision availability independently of row and publication metadata."""
        known = _known_at(self.revision_first_known, cutoff)
        return self.source_revision is None or known


class SourceRevisionPin(_CryptoRecord):
    """Select one source dataset revision within a bounded view."""

    source: _Text
    dataset: _Text
    revision: _Text

    def matches(self, evidence: SourceEvidence) -> bool:
        return (evidence.source, evidence.dataset, evidence.source_revision) == (
            self.source,
            self.dataset,
            self.revision,
        )
