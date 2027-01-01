"""Exact source evidence and UTC clocks for crypto market records."""

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal, Self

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
_INTERVAL_SCALES = {
    "us": 1,
    "ms": 1_000,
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
    if isinstance(value, (tuple, list)):
        return tuple(_record_fields(item) for item in value)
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
        if not _MIN_US <= self.value * _INTERVAL_SCALES[self.unit] <= _MAX_US:
            raise ValueError("timestamp exceeds the signed 64-bit microsecond range")
        return self

    @property
    def microseconds(self) -> int:
        return self.value * _INTERVAL_SCALES[self.unit]

    def exclusive_end_microseconds(self) -> int:
        """Advance by one original tick for an inclusive source close."""
        result = (self.value + 1) * _INTERVAL_SCALES[self.unit]
        if result > _MAX_US:
            raise OverflowError("exclusive close exceeds the signed 64-bit microsecond range")
        return result

    def to_datetime(self) -> datetime:
        """Convert exactly to an aware UTC datetime within Python's calendar range."""
        return _EPOCH + timedelta(microseconds=self.microseconds)

    def agrees_with(self, other: "EpochTimestamp") -> bool:
        """Compare times in their common, coarser source precision."""
        scale = max(_INTERVAL_SCALES[self.unit], _INTERVAL_SCALES[other.unit])
        return self.microseconds // scale == other.microseconds // scale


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
        if self.start.microseconds >= exclusive_end:
            raise ValueError("window must have a positive duration")
        return self

    @property
    def end_microseconds(self) -> int:
        if self.end_inclusive:
            return self.end.exclusive_end_microseconds()
        return self.end.microseconds

    def contains(self, timestamp: EpochTimestamp) -> bool:
        return self.start.microseconds <= timestamp.microseconds < self.end_microseconds


class SourceInterval(_CryptoRecord):
    """Positive source duration retaining its original unit."""

    value: Annotated[StrictInt, Field(gt=0)]
    unit: Literal["us", "ms", "s", "m", "h", "d"]

    @property
    def microseconds(self) -> int:
        return self.value * _INTERVAL_SCALES[self.unit]


def _known_at(first_known: EpochTimestamp | None, cutoff: EpochTimestamp) -> bool:
    return first_known is not None and first_known.microseconds <= cutoff.microseconds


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
        return self.source_revision is None or _known_at(self.revision_first_known, cutoff)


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
