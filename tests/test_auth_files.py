import os
import stat
import traceback
from pathlib import Path

import pytest

from joseph_api import auth

FIELDS = ("username", "password")


def _declaration() -> auth.AuthDeclaration:
    return auth.AuthDeclaration(provider="example", fields=FIELDS)


def _write_config(path: Path, entries: dict[str, str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{key}={value}\n" for key, value in entries.items()), encoding="utf-8")
    path.chmod(0o600)
    return path


def _xdg_file_entries() -> dict[str, str]:
    return {
        "JOSEPH_EXAMPLE_USERNAME": "xdg-account",
        "JOSEPH_EXAMPLE_PASSWORD": "xdg-secret",
    }


def _legacy_file_entries() -> dict[str, str]:
    return {
        "JOSEPH_EXAMPLE_USERNAME": "legacy-account",
        "JOSEPH_EXAMPLE_PASSWORD": "legacy-secret",
    }


def test_xdg_file_shadows_legacy(tmp_path: Path) -> None:
    config = _write_config(tmp_path / "xdg" / "joseph" / ".env", _xdg_file_entries())
    legacy = _write_config(tmp_path / "home" / ".joseph_core" / ".env", _legacy_file_entries())
    legacy.chmod(0o644)  # unsafe: would fail if the legacy file were read
    credentials = auth.resolve_auth(
        _declaration(),
        environment={},
        xdg_config_home=str(tmp_path / "xdg"),
        home=tmp_path / "home",
    )
    assert credentials.field("username") == "xdg-account"
    assert credentials.field("password") == "xdg-secret"
    assert credentials.source("username") == "file"
    assert credentials.auth_source.kind == "file"
    assert credentials.auth_source.path == str(config)


def test_legacy_file_is_used_when_xdg_absent(tmp_path: Path) -> None:
    legacy = _write_config(tmp_path / "home" / ".joseph_core" / ".env", _legacy_file_entries())
    credentials = auth.resolve_auth(
        _declaration(),
        environment={},
        xdg_config_home=str(tmp_path / "xdg"),
        home=tmp_path / "home",
    )
    assert credentials.field("username") == "legacy-account"
    assert credentials.field("password") == "legacy-secret"
    assert credentials.source("username") == "legacy_file"
    assert credentials.field_sources == {"username": "legacy_file", "password": "legacy_file"}
    assert credentials.auth_source.kind == "legacy_file"
    assert credentials.auth_source.path == str(legacy)


def test_missing_file_in_ordinary_mode_continues_with_explicit(tmp_path: Path) -> None:
    credentials = auth.resolve_auth(
        _declaration(),
        explicit={"username": "explicit-account", "password": "explicit-secret"},
        environment={},
        xdg_config_home=str(tmp_path / "xdg"),
        home=tmp_path / "home",
    )
    assert credentials.field("username") == "explicit-account"
    assert credentials.auth_source.kind == "explicit"
    assert credentials.auth_source.path is None


def test_missing_file_and_absent_field_fails_closed_by_field_name(tmp_path: Path) -> None:
    with pytest.raises(ValueError) as caught:
        auth.resolve_auth(
            _declaration(),
            explicit={"password": "explicit-secret"},
            environment={},
            xdg_config_home=str(tmp_path / "xdg"),
            home=tmp_path / "home",
        )
    message = str(caught.value)
    assert "username" in message
    assert "JOSEPH_EXAMPLE_USERNAME" in message
    assert "explicit-secret" not in message


def test_controlled_mode_requires_the_shared_file(tmp_path: Path) -> None:
    xdg = tmp_path / "xdg"
    with pytest.raises(ValueError) as caught:
        auth.resolve_auth(
            _declaration(),
            explicit={"username": "explicit-account", "password": "explicit-secret"},
            controlled=True,
            xdg_config_home=str(xdg),
            home=tmp_path / "home",
        )
    message = str(caught.value)
    assert "Missing required shared file" in message
    assert str(xdg / "joseph" / ".env") in message
    assert "explicit-secret" not in message


def test_controlled_mode_resolves_from_the_shared_file(tmp_path: Path) -> None:
    _write_config(tmp_path / "xdg" / "joseph" / ".env", _xdg_file_entries())
    credentials = auth.resolve_auth(
        _declaration(),
        controlled=True,
        environment={},
        xdg_config_home=str(tmp_path / "xdg"),
        home=tmp_path / "home",
    )
    assert credentials.field("username") == "xdg-account"
    assert credentials.source("username") == "file"


def test_group_readable_file_fails_without_chmod_or_content(tmp_path: Path) -> None:
    config = _write_config(tmp_path / "xdg" / "joseph" / ".env", _xdg_file_entries())
    config.chmod(0o640)
    with pytest.raises(ValueError) as caught:
        auth.resolve_auth(
            _declaration(),
            environment={},
            xdg_config_home=str(tmp_path / "xdg"),
            home=tmp_path / "home",
        )
    message = str(caught.value)
    assert "Unsafe shared file" in message
    assert str(config) in message
    assert "xdg-account" not in message
    assert "xdg-secret" not in "".join(traceback.format_exception(caught.value))
    assert stat.S_IMODE(config.stat().st_mode) == 0o640


def test_foreign_owned_file_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _write_config(tmp_path / "xdg" / "joseph" / ".env", _xdg_file_entries())
    monkeypatch.setattr("os.geteuid", lambda: config.stat().st_uid + 1)
    with pytest.raises(ValueError) as caught:
        auth.resolve_auth(
            _declaration(),
            environment={},
            xdg_config_home=str(tmp_path / "xdg"),
            home=tmp_path / "home",
        )
    assert "xdg-secret" not in "".join(traceback.format_exception(caught.value))


def test_directory_at_selected_path_fails_closed(tmp_path: Path) -> None:
    selected = tmp_path / "xdg" / "joseph" / ".env"
    selected.mkdir(parents=True)
    with pytest.raises(ValueError) as caught:
        auth.resolve_auth(
            _declaration(),
            environment={},
            xdg_config_home=str(tmp_path / "xdg"),
            home=tmp_path / "home",
        )
    message = str(caught.value)
    assert "Unsafe shared file" in message
    assert str(selected) in message
    assert "xdg-account" not in message
    assert "xdg-secret" not in message


@pytest.mark.skipif(os.name != "posix", reason="requires a POSIX FIFO")
def test_fifo_at_selected_path_fails_closed(tmp_path: Path) -> None:
    selected = tmp_path / "xdg" / "joseph" / ".env"
    selected.parent.mkdir(parents=True)
    os.mkfifo(selected, 0o600)
    with pytest.raises(ValueError) as caught:
        auth.resolve_auth(
            _declaration(),
            environment={},
            xdg_config_home=str(tmp_path / "xdg"),
            home=tmp_path / "home",
        )
    message = str(caught.value)
    assert "Unsafe shared file" in message
    assert str(selected) in message
    assert "xdg-account" not in message
    assert "xdg-secret" not in message


def test_unsafe_legacy_file_fails_closed(tmp_path: Path) -> None:
    legacy = _write_config(tmp_path / "home" / ".joseph_core" / ".env", _legacy_file_entries())
    legacy.chmod(0o644)
    with pytest.raises(ValueError) as caught:
        auth.resolve_auth(
            _declaration(),
            environment={},
            xdg_config_home=str(tmp_path / "xdg"),
            home=tmp_path / "home",
        )
    message = str(caught.value)
    assert "Unsafe shared file" in message
    assert str(legacy) in message
    assert str(tmp_path / "xdg" / "joseph" / ".env") not in message
    assert "legacy-secret" not in message
    assert "legacy-secret" not in "".join(traceback.format_exception(caught.value))
    assert stat.S_IMODE(legacy.stat().st_mode) == 0o644
