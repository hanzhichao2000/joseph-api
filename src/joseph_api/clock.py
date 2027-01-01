"""Exact UTC epoch nanosecond clock for opt-in execution interfaces."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any, Self, SupportsIndex

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MIN_NS = -(2**63) + 1
_MAX_NS = 2**63 - 1
_PATTERN = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})\.(\d{7,9})(Z|\+00:00)\Z")


def _datetime_ns(value: datetime) -> int:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("clock must be an aware UTC datetime")
    if value.utcoffset() != timedelta(0):
        raise ValueError("clock must be an aware UTC datetime")
    # Construct a plain datetime to avoid invoking subclass arithmetic.
    plain = datetime(
        value.year,
        value.month,
        value.day,
        value.hour,
        value.minute,
        value.second,
        value.microsecond,
        tzinfo=UTC,
    )
    delta = plain - _EPOCH
    return ((delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds) * 1000


class EpochNanosecond(datetime):
    """UTC instant with an authoritative signed integer nanosecond count."""

    __slots__ = ("_epoch_ns",)
    _epoch_ns: int

    def __new__(cls, epoch_ns: int) -> Self:
        if type(epoch_ns) is not int:
            raise TypeError("epoch_ns must be an integer")
        if not _MIN_NS <= epoch_ns <= _MAX_NS:
            raise ValueError("epoch_ns is outside the supported range")
        micros, _ = divmod(epoch_ns, 1000)
        value = _EPOCH + timedelta(microseconds=micros)
        result = datetime.__new__(
            cls,
            value.year,
            value.month,
            value.day,
            value.hour,
            value.minute,
            value.second,
            value.microsecond,
            tzinfo=UTC,
        )
        object.__setattr__(result, "_epoch_ns", epoch_ns)
        return result

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("EpochNanosecond is immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("EpochNanosecond is immutable")

    @property
    def epoch_ns(self) -> int:
        return self._epoch_ns

    @classmethod
    def parse(cls, text: str) -> EpochNanosecond:
        match = _PATTERN.fullmatch(text)
        if match is None:
            raise ValueError("expected UTC RFC3339 with 7 to 9 fractional digits")
        whole = datetime.fromisoformat(match.group(1)).replace(tzinfo=UTC)
        return cls(_datetime_ns(whole) + int(match.group(2).ljust(9, "0")))

    @classmethod
    def from_datetime(cls, clock: datetime) -> EpochNanosecond:
        if isinstance(clock, cls):
            return clock
        if type(clock) is not datetime:
            raise TypeError("clock must be a built-in datetime")
        return cls(_datetime_ns(clock))

    def isoformat(self, sep: str = "T", timespec: str = "auto") -> str:
        if timespec not in ("auto", "nanoseconds"):
            raise ValueError("exact clock requires nanosecond precision")
        base = datetime(self.year, self.month, self.day, self.hour, self.minute, self.second)
        return f"{base.isoformat(sep=sep)}.{self.epoch_ns % 1_000_000_000:09d}+00:00"

    def __str__(self) -> str:
        return self.isoformat(sep=" ")

    def __repr__(self) -> str:
        return f"EpochNanosecond({self.epoch_ns})"

    def __reduce_ex__(self, protocol: SupportsIndex) -> tuple[Any, tuple[int]]:
        return (type(self), (self.epoch_ns,))

    def __copy__(self) -> EpochNanosecond:
        return self

    def __deepcopy__(self, memo: dict[int, Any]) -> EpochNanosecond:
        return self

    def _other_ns(self, other: object) -> int | None:
        if isinstance(other, EpochNanosecond):
            return other.epoch_ns
        if isinstance(other, datetime):
            if other.tzinfo is None or other.utcoffset() is None:
                return None
            # Comparisons support all aware datetimes, including non-UTC offsets.
            plain = datetime(
                other.year,
                other.month,
                other.day,
                other.hour,
                other.minute,
                other.second,
                other.microsecond,
                tzinfo=other.tzinfo,
                fold=other.fold,
            )
            delta = plain - _EPOCH
            return ((delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds) * 1000
        return None

    def __eq__(self, other: object) -> bool:
        ns = self._other_ns(other)
        return False if ns is None else self.epoch_ns == ns

    def __ne__(self, other: object) -> bool:
        return not self == other

    def __lt__(self, other: date) -> bool:
        ns = self._other_ns(other)
        return NotImplemented if ns is None else self.epoch_ns < ns

    def __le__(self, other: date) -> bool:
        ns = self._other_ns(other)
        return NotImplemented if ns is None else self.epoch_ns <= ns

    def __gt__(self, other: date) -> bool:
        ns = self._other_ns(other)
        return NotImplemented if ns is None else self.epoch_ns > ns

    def __ge__(self, other: date) -> bool:
        ns = self._other_ns(other)
        return NotImplemented if ns is None else self.epoch_ns >= ns

    def __hash__(self) -> int:
        if self.epoch_ns % 1000 == 0:
            return hash(
                datetime(
                    self.year,
                    self.month,
                    self.day,
                    self.hour,
                    self.minute,
                    self.second,
                    self.microsecond,
                    tzinfo=UTC,
                )
            )
        return hash((EpochNanosecond, self.epoch_ns))

    def __add__(self, other: timedelta) -> EpochNanosecond:
        if not isinstance(other, timedelta):
            return NotImplemented
        ns = ((other.days * 86400 + other.seconds) * 1_000_000 + other.microseconds) * 1000
        return type(self)(self.epoch_ns + ns)

    __radd__ = __add__

    def __sub__(self, other: Any) -> Any:
        if isinstance(other, timedelta):
            return self + -other
        ns = self._other_ns(other)
        if ns is None:
            return NotImplemented
        delta = self.epoch_ns - ns
        if delta % 1000:
            raise ValueError("timedelta cannot represent a nanosecond difference")
        return timedelta(microseconds=delta // 1000)

    def __rsub__(self, other: datetime) -> timedelta:
        result = self - other
        if result is NotImplemented:
            return NotImplemented
        return -result  # type: ignore[no-any-return]

    def replace(self, *args: Any, **kwargs: Any) -> EpochNanosecond:
        raise TypeError("replace is unsupported for exact clocks")

    def astimezone(self, tz: tzinfo | None = None) -> EpochNanosecond:
        if tz is UTC:
            return self
        raise ValueError("exact clocks support UTC only")

    def time(self) -> Any:
        if self.epoch_ns % 1000:
            raise ValueError("time cannot represent nanoseconds")
        return datetime.time(self)

    def timetz(self) -> Any:
        if self.epoch_ns % 1000:
            raise ValueError("time cannot represent nanoseconds")
        return datetime.timetz(self)

    def strftime(self, format: str) -> str:
        if self.epoch_ns % 1000 and "%f" in format:
            raise ValueError("strftime cannot represent nanoseconds")
        return datetime.strftime(self, format)

    def __format__(self, format_spec: str) -> str:
        if not format_spec:
            return str(self)
        return self.strftime(format_spec)

    def timestamp(self) -> float:
        raise TypeError("floating-point timestamps cannot represent exact nanoseconds")
