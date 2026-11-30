from pathlib import Path

import pytest

from joseph_api import auth, env

FIELDS = ("username", "password")


def _declaration(
    allow_environment: bool = False, allow_override: bool = False
) -> auth.AuthDeclaration:
    return auth.AuthDeclaration(
        provider="example",
        fields=FIELDS,
        allow_environment=allow_environment,
        allow_override=allow_override,
    )


def _write_config(path: Path, entries: dict[str, str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{key}={value}\n" for key, value in entries.items()), encoding="utf-8")
    path.chmod(0o600)
    return path


def _file_entries() -> dict[str, str]:
    return {
        "JOSEPH_EXAMPLE_USERNAME": "file-account",
        "JOSEPH_EXAMPLE_PASSWORD": "file-secret",
    }


def _environment_entries() -> dict[str, str]:
    return {
        "JOSEPH_EXAMPLE_USERNAME": "environment-account",
        "JOSEPH_EXAMPLE_PASSWORD": "environment-secret",
    }


def _explicit_entries() -> dict[str, str]:
    return {"username": "explicit-account", "password": "explicit-secret"}


def test_explicit_values_are_used_when_alone(tmp_path: Path) -> None:
    credentials = auth.resolve_auth(
        _declaration(),
        explicit=_explicit_entries(),
        environment={},
        xdg_config_home=str(tmp_path / "xdg"),
        home=tmp_path / "home",
    )
    assert credentials.field("username") == "explicit-account"
    assert credentials.field("password") == "explicit-secret"
    assert credentials.source("username") == "explicit"
    assert credentials.field_sources == {"username": "explicit", "password": "explicit"}
    assert credentials.auth_source.kind == "explicit"


def test_file_values_are_used_when_alone(tmp_path: Path) -> None:
    config = _write_config(tmp_path / "xdg" / "joseph" / ".env", _file_entries())
    credentials = auth.resolve_auth(
        _declaration(),
        environment={},
        xdg_config_home=str(tmp_path / "xdg"),
        home=tmp_path / "home",
    )
    assert credentials.field("username") == "file-account"
    assert credentials.field("password") == "file-secret"
    assert credentials.source("username") == "file"
    assert credentials.field_sources == {"username": "file", "password": "file"}
    assert credentials.auth_source.kind == "file"
    assert credentials.auth_source.path == str(config)


def test_environment_values_are_used_with_opt_in(tmp_path: Path) -> None:
    credentials = auth.resolve_auth(
        _declaration(allow_environment=True),
        environment=_environment_entries(),
        xdg_config_home=str(tmp_path / "xdg"),
        home=tmp_path / "home",
    )
    assert credentials.field("username") == "environment-account"
    assert credentials.field("password") == "environment-secret"
    assert credentials.source("username") == "environment"
    assert credentials.field_sources == {"username": "environment", "password": "environment"}
    assert credentials.auth_source.kind == "environment"


def test_environment_without_opt_in_fails_naming_the_key(tmp_path: Path) -> None:
    with pytest.raises(ValueError) as caught:
        auth.resolve_auth(
            _declaration(),
            environment=_environment_entries(),
            xdg_config_home=str(tmp_path / "xdg"),
            home=tmp_path / "home",
        )
    message = str(caught.value)
    assert "JOSEPH_EXAMPLE_USERNAME" in message
    assert "environment" in message
    assert "environment-account" not in message
    assert "environment-secret" not in message


def test_explicit_wins_over_file_and_environment(tmp_path: Path) -> None:
    _write_config(tmp_path / "xdg" / "joseph" / ".env", _file_entries())
    credentials = auth.resolve_auth(
        _declaration(allow_environment=True),
        explicit=_explicit_entries(),
        environment=_environment_entries(),
        xdg_config_home=str(tmp_path / "xdg"),
        home=tmp_path / "home",
    )
    assert credentials.field("username") == "explicit-account"
    assert credentials.field("password") == "explicit-secret"
    assert credentials.field_sources == {"username": "explicit", "password": "explicit"}


def test_sources_are_recorded_per_field(tmp_path: Path) -> None:
    _write_config(
        tmp_path / "xdg" / "joseph" / ".env",
        {"JOSEPH_EXAMPLE_USERNAME": "file-account"},
    )
    credentials = auth.resolve_auth(
        _declaration(),
        explicit={"password": "explicit-secret"},
        environment={},
        xdg_config_home=str(tmp_path / "xdg"),
        home=tmp_path / "home",
    )
    assert credentials.field("username") == "file-account"
    assert credentials.field("password") == "explicit-secret"
    assert credentials.field_sources == {"username": "file", "password": "explicit"}


def test_file_wins_over_environment_without_override(tmp_path: Path) -> None:
    _write_config(tmp_path / "xdg" / "joseph" / ".env", _file_entries())
    credentials = auth.resolve_auth(
        _declaration(allow_environment=True),
        environment=_environment_entries(),
        xdg_config_home=str(tmp_path / "xdg"),
        home=tmp_path / "home",
    )
    assert credentials.field("username") == "file-account"
    assert credentials.field("password") == "file-secret"
    assert credentials.field_sources == {"username": "file", "password": "file"}


def test_disallowed_environment_value_fails_even_when_the_file_has_the_field(
    tmp_path: Path,
) -> None:
    _write_config(tmp_path / "xdg" / "joseph" / ".env", _file_entries())
    with pytest.raises(ValueError) as caught:
        auth.resolve_auth(
            _declaration(),
            environment=_environment_entries(),
            xdg_config_home=str(tmp_path / "xdg"),
            home=tmp_path / "home",
        )
    message = str(caught.value)
    assert "JOSEPH_EXAMPLE_USERNAME" in message
    assert "environment" in message
    for canary in ("file-account", "file-secret", "environment-account", "environment-secret"):
        assert canary not in message


def test_disallowed_environment_value_fails_even_with_explicit_and_file(
    tmp_path: Path,
) -> None:
    _write_config(tmp_path / "xdg" / "joseph" / ".env", _file_entries())
    with pytest.raises(ValueError) as caught:
        auth.resolve_auth(
            _declaration(),
            explicit={"username": "explicit-account", "password": "explicit-secret"},
            environment={"JOSEPH_EXAMPLE_USERNAME": "environment-account"},
            xdg_config_home=str(tmp_path / "xdg"),
            home=tmp_path / "home",
        )
    message = str(caught.value)
    assert "JOSEPH_EXAMPLE_USERNAME" in message
    assert "environment" in message
    for canary in ("explicit-account", "explicit-secret", "environment-account"):
        assert canary not in message


def test_environment_overrides_file_only_with_opt_in(tmp_path: Path) -> None:
    _write_config(tmp_path / "xdg" / "joseph" / ".env", _file_entries())
    credentials = auth.resolve_auth(
        _declaration(allow_environment=True, allow_override=True),
        environment=_environment_entries(),
        xdg_config_home=str(tmp_path / "xdg"),
        home=tmp_path / "home",
    )
    assert credentials.field("username") == "environment-account"
    assert credentials.field("password") == "environment-secret"
    assert credentials.field_sources == {"username": "environment", "password": "environment"}


def test_missing_required_field_produces_no_credential(tmp_path: Path) -> None:
    with pytest.raises(ValueError) as caught:
        auth.resolve_auth(
            _declaration(allow_environment=True),
            explicit={"password": "explicit-secret"},
            environment={},
            xdg_config_home=str(tmp_path / "xdg"),
            home=tmp_path / "home",
        )
    message = str(caught.value)
    assert "username" in message
    assert "JOSEPH_EXAMPLE_USERNAME" in message
    assert "explicit-secret" not in message


def test_registry_prefix_is_reserved_without_registering_declarations(
    tmp_path: Path,
) -> None:
    registry = env.Registry()
    credentials = auth.resolve_auth(
        _declaration(),
        registry=registry,
        explicit=_explicit_entries(),
        environment={},
        xdg_config_home=str(tmp_path / "xdg"),
        home=tmp_path / "home",
    )
    assert credentials.field("username") == "explicit-account"
    assert registry.finalize() == ()
    registry.register(env.Declaration("mini", "JOSEPH_MINI_VALUE"))
    registry.finalize()
    values, diagnostics = registry.resolve_sources(
        {
            "JOSEPH_EXAMPLE_USERNAME": "file-account",
            "JOSEPH_MINI_VALUE": "mini-value",
        },
        {},
    )
    assert values == {"JOSEPH_MINI_VALUE": "mini-value"}
    assert diagnostics == ()
