import copy
import dataclasses
import json
import pickle
from pathlib import Path

import pytest

from joseph_api import auth

FIELDS = ("username", "password")


def _resolved(tmp_path: Path) -> tuple[auth.Credentials, Path]:
    config = tmp_path / "xdg" / "joseph" / ".env"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        "JOSEPH_EXAMPLE_USERNAME=file-account\nJOSEPH_EXAMPLE_PASSWORD=file-secret\n",
        encoding="utf-8",
    )
    config.chmod(0o600)
    credentials = auth.resolve_auth(
        auth.AuthDeclaration(provider="example", fields=FIELDS),
        explicit={"password": "explicit-secret"},
        environment={},
        xdg_config_home=str(tmp_path / "xdg"),
        home=tmp_path / "home",
    )
    return credentials, config


def _canaries() -> tuple[str, ...]:
    return ("file-account", "file-secret", "explicit-account", "explicit-secret")


def test_repr_and_str_show_names_and_sources_only(tmp_path: Path) -> None:
    credentials, _ = _resolved(tmp_path)
    rendered = repr(credentials) + str(credentials)
    assert "username" in rendered
    assert "password" in rendered
    assert "explicit" in rendered
    assert "file" in rendered
    for canary in _canaries():
        assert canary not in rendered


def test_values_are_reachable_only_by_field_name(tmp_path: Path) -> None:
    credentials, _ = _resolved(tmp_path)
    assert credentials.field("username") == "file-account"
    assert credentials.fields == FIELDS
    assert not hasattr(credentials, "username")
    assert not hasattr(credentials, "password")
    assert not hasattr(credentials, "asdict")
    with pytest.raises(KeyError) as caught:
        credentials.field("token")
    assert "token" in str(caught.value)
    with pytest.raises(AttributeError):
        credentials.fields = FIELDS
    with pytest.raises(TypeError):
        iter(credentials)


def test_key_error_names_the_field_without_values(tmp_path: Path) -> None:
    credentials, _ = _resolved(tmp_path)
    with pytest.raises(KeyError) as caught:
        credentials.source("token")
    assert "token" in str(caught.value)
    for canary in _canaries():
        assert canary not in str(caught.value)


def test_manifest_view_contains_no_values(tmp_path: Path) -> None:
    credentials, config = _resolved(tmp_path)
    manifest = {
        "credentials": repr(credentials),
        "field_sources": dict(credentials.field_sources),
        "auth_source": credentials.auth_source.as_dict(),
    }
    serialized = json.dumps(manifest)
    for canary in _canaries():
        assert canary not in serialized
    assert credentials.auth_source.path == str(config)


def test_values_are_not_exposed_as_an_attribute(tmp_path: Path) -> None:
    credentials, _ = _resolved(tmp_path)
    assert not hasattr(credentials, "_values")
    assert not hasattr(credentials, "__values")
    assert "_values" not in dir(credentials)
    assert "__values" not in dir(credentials)
    assert not hasattr(credentials, "_sources")
    assert not hasattr(credentials, "_auth_source")


def test_json_serialization_never_sees_values(tmp_path: Path) -> None:
    credentials, _ = _resolved(tmp_path)
    with pytest.raises(TypeError):
        json.dumps(credentials)
    rendered = json.dumps(credentials, default=str)
    for canary in _canaries():
        assert canary not in rendered
    with pytest.raises(TypeError):
        vars(credentials)


def test_reflection_reaches_only_a_read_only_view(tmp_path: Path) -> None:
    credentials, _ = _resolved(tmp_path)
    reflected = credentials._Credentials__values
    assert reflected["username"] == "file-account"
    with pytest.raises(TypeError):
        reflected["username"] = "canary-value"


def test_equal_instances_have_equal_hashes_regardless_of_mapping_order(
    tmp_path: Path,
) -> None:
    record = auth.AuthSource(kind="explicit", path=None, keys_present=("username", "password"))
    first = auth.Credentials(
        ("username", "password"),
        {"username": "canary-account", "password": "canary-secret"},
        {"username": "explicit", "password": "explicit"},
        record,
    )
    second = auth.Credentials(
        ("username", "password"),
        {"password": "canary-secret", "username": "canary-account"},
        {"password": "explicit", "username": "explicit"},
        record,
    )
    assert first == second
    assert hash(first) == hash(second)


def test_no_dict_conversion_exists(tmp_path: Path) -> None:
    credentials, _ = _resolved(tmp_path)
    with pytest.raises(TypeError):
        dataclasses.asdict(credentials)  # type: ignore[arg-type]


def test_credentials_refuse_serialization(tmp_path: Path) -> None:
    credentials, _ = _resolved(tmp_path)
    for protocol in range(pickle.HIGHEST_PROTOCOL + 1):
        with pytest.raises(TypeError) as caught:
            pickle.dumps(credentials, protocol=protocol)
        message = str(caught.value)
        for canary in _canaries():
            assert canary not in message
    with pytest.raises(TypeError) as caught:
        copy.copy(credentials)
    assert "serialization" in str(caught.value)
    with pytest.raises(TypeError) as caught:
        copy.deepcopy(credentials)
    assert "serialization" in str(caught.value)
    for canary in _canaries():
        assert canary not in str(caught.value)


def test_field_sources_view_is_read_only(tmp_path: Path) -> None:
    credentials, _ = _resolved(tmp_path)
    sources = credentials.field_sources
    assert dict(sources) == {"username": "file", "password": "explicit"}
    with pytest.raises(TypeError):
        sources["username"] = "environment"  # type: ignore[index]


def test_auth_source_record_carries_kind_path_and_field_names(tmp_path: Path) -> None:
    credentials, config = _resolved(tmp_path)
    record = credentials.auth_source
    assert record == auth.AuthSource(kind="file", path=str(config), keys_present=FIELDS)
    assert record.as_dict() == {
        "kind": "file",
        "path": str(config),
        "keys_present": ["username", "password"],
    }
    serialized = json.dumps(record.as_dict())
    for canary in _canaries():
        assert canary not in serialized


def test_identical_resolutions_compare_equal(tmp_path: Path) -> None:
    first, _ = _resolved(tmp_path)
    second, _ = _resolved(tmp_path)
    assert first == second
    assert hash(first) == hash(second)
    other = auth.resolve_auth(
        auth.AuthDeclaration(provider="example", fields=FIELDS),
        explicit={"username": "explicit-account", "password": "explicit-secret"},
        environment={},
        xdg_config_home=str(tmp_path / "xdg"),
        home=tmp_path / "home",
    )
    assert first != other
    assert first != object()
