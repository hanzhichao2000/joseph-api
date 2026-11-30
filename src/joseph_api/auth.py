"""Provider-declared credential resolution."""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Literal, NoReturn

from joseph_api.env import Registry, config_path, read_shared_file


@dataclass(frozen=True)
class AuthDeclaration:
    """The credential fields a provider needs, with per-source opt-in."""

    provider: str
    fields: tuple[str, ...]
    allow_environment: bool = False
    allow_override: bool = False

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9]*", self.provider):
            raise ValueError(f"Invalid provider name: {self.provider}")
        fields = tuple(self.fields)
        if not fields:
            raise ValueError(f"Provider {self.provider} declares no fields")
        seen: set[str] = set()
        for field in fields:
            if not re.fullmatch(r"[a-z][a-z0-9_]*", field):
                raise ValueError(f"Invalid field name: {field}")
            if field in seen:
                raise ValueError(f"Duplicate field name: {field}")
            seen.add(field)
        if self.allow_override and not self.allow_environment:
            raise ValueError(f"Provider {self.provider} allows override without environment opt-in")
        object.__setattr__(self, "fields", fields)

    @property
    def prefix(self) -> str:
        return f"JOSEPH_{self.provider.upper()}_"

    def key(self, field: str) -> str:
        return f"JOSEPH_{self.provider.upper()}_{field.upper()}"

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(self.key(field) for field in self.fields)

    def disagreeing_keys(self, other: "AuthDeclaration") -> tuple[str, ...] | None:
        if other.provider != self.provider:
            return None
        if self == other:
            return ()
        keys = [self.key(field) for field in self.fields if field not in other.fields]
        keys.extend(self.key(field) for field in other.fields if field not in self.fields)
        if (
            self.allow_environment != other.allow_environment
            or self.allow_override != other.allow_override
        ):
            keys = list(dict.fromkeys(keys + list(self.keys) + list(other.keys)))
        return tuple(keys)


@dataclass(frozen=True)
class AuthSource:
    """Receipt record of where a credential set was resolved from."""

    kind: Literal["file", "legacy_file", "explicit", "environment"]
    path: str | None
    keys_present: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "keys_present", tuple(self.keys_present))

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "path": self.path,
            "keys_present": list(self.keys_present),
        }


class Credentials:
    """Resolved credential values, reachable only by field name.

    Values are held privately in name-mangled slots as read-only mapping views, never
    rendered by ``repr``/``str`` and never exposed as attributes, a mutable mapping, or a
    dataclass-style dict conversion; ``field()`` is the only value accessor. Instances are
    immutable, do not support iteration, and refuse serialization: pickling and copying
    raise ``TypeError`` instead of emitting the values. Ordinary access, mutation,
    iteration, and serialization are all refused; deliberate reflection such as reading the
    name-mangled slots directly is not defended against, and even that reaches only a
    read-only view.
    """

    __slots__ = ("__auth_source", "__sources", "__values", "fields")

    fields: tuple[str, ...]
    __values: Mapping[str, str]
    __sources: Mapping[str, str]
    __auth_source: AuthSource

    def __init__(
        self,
        fields: tuple[str, ...],
        values: Mapping[str, str],
        sources: Mapping[str, str],
        auth_source: AuthSource,
    ) -> None:
        object.__setattr__(self, "fields", tuple(fields))
        object.__setattr__(self, "_Credentials__values", MappingProxyType(dict(values)))
        object.__setattr__(self, "_Credentials__sources", MappingProxyType(dict(sources)))
        object.__setattr__(self, "_Credentials__auth_source", auth_source)

    def field(self, name: str) -> str:
        return self.__values[name]

    def source(self, name: str) -> str:
        return self.__sources[name]

    @property
    def field_sources(self) -> Mapping[str, str]:
        return self.__sources

    @property
    def auth_source(self) -> AuthSource:
        return self.__auth_source

    def __repr__(self) -> str:
        return f"Credentials(fields={self.fields!r}, sources={dict(self.__sources)!r})"

    __str__ = __repr__

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("Credentials are immutable")

    def __delattr__(self, name: str) -> None:
        raise AttributeError("Credentials are immutable")

    def __reduce__(self) -> NoReturn:
        raise TypeError("Credentials do not support serialization")

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Credentials):
            return NotImplemented
        return (
            self.fields == other.fields
            and self.__values == other.__values
            and self.__sources == other.__sources
            and self.__auth_source == other.__auth_source
        )

    def __hash__(self) -> int:
        return hash(
            (
                self.fields,
                tuple((name, self.__values[name]) for name in self.fields),
                tuple((name, self.__sources[name]) for name in self.fields),
                self.__auth_source,
            )
        )


def _read_credential_file(path: Path, *, controlled: bool = False) -> dict[str, str] | None:
    try:
        return read_shared_file(path, controlled=controlled)
    except ValueError as error:
        raise ValueError(f"credential file {path}: {error}") from None


def resolve_auth(
    declaration: AuthDeclaration,
    *,
    registry: Registry | None = None,
    explicit: Mapping[str, str] | None = None,
    environment: Mapping[str, str] | None = None,
    controlled: bool = False,
    xdg_config_home: str | None = None,
    home: Path | None = None,
) -> Credentials:
    home_dir = home if home is not None else Path.home()
    xdg = xdg_config_home if xdg_config_home is not None else os.environ.get("XDG_CONFIG_HOME")
    path = config_path(xdg, home_dir)
    file_values: dict[str, str] = {}
    file_kind: Literal["file", "legacy_file"] | None = None
    file_path: Path | None = None
    read = _read_credential_file(path, controlled=controlled)
    if read is not None:
        file_values, file_kind, file_path = read, "file", path
    else:
        legacy = home_dir / ".joseph_core" / ".env"
        read = _read_credential_file(legacy)
        if read is not None:
            file_values, file_kind, file_path = read, "legacy_file", legacy

    if registry is not None:
        registry.reserve(declaration.provider, declaration.prefix)

    explicit_values: Mapping[str, str] = {} if explicit is None else explicit
    environment_values: Mapping[str, str] = os.environ if environment is None else environment

    if not declaration.allow_environment:
        for field in declaration.fields:
            key = declaration.key(field)
            if key in environment_values:
                raise ValueError(f"Disallowed environment source: {key}")

    values: dict[str, str] = {}
    sources: dict[str, str] = {}
    for field in declaration.fields:
        key = declaration.key(field)
        if field in explicit_values:
            values[field] = explicit_values[field]
            sources[field] = "explicit"
            continue
        if (
            file_kind is not None
            and key in file_values
            and (key not in environment_values or not declaration.allow_override)
        ):
            values[field] = file_values[key]
            sources[field] = file_kind
            continue
        if key in environment_values:
            values[field] = environment_values[key]
            sources[field] = "environment"
            continue
        raise ValueError(f"Missing required credential field: {field} ({key})")

    kind: Literal["file", "legacy_file", "explicit", "environment"]
    if file_kind is not None:
        kind = file_kind
    elif all(source == "explicit" for source in sources.values()):
        kind = "explicit"
    else:
        kind = "environment"
    auth_source = AuthSource(
        kind=kind,
        path=str(file_path) if file_path is not None else None,
        keys_present=tuple(values),
    )
    return Credentials(declaration.fields, values, sources, auth_source)
