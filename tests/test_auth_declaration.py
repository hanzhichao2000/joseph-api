import ast
from pathlib import Path

import pytest

from joseph_api import auth, env


def test_declaration_derives_registry_keys() -> None:
    declaration = auth.AuthDeclaration(provider="example", fields=("username", "password"))
    assert declaration.prefix == "JOSEPH_EXAMPLE_"
    assert declaration.key("username") == "JOSEPH_EXAMPLE_USERNAME"
    assert declaration.key("password") == "JOSEPH_EXAMPLE_PASSWORD"
    assert declaration.keys == ("JOSEPH_EXAMPLE_USERNAME", "JOSEPH_EXAMPLE_PASSWORD")


def test_environment_and_override_are_opt_in() -> None:
    declaration = auth.AuthDeclaration(provider="example", fields=("username", "password"))
    assert declaration.allow_environment is False
    assert declaration.allow_override is False
    opted_in = auth.AuthDeclaration(
        provider="example",
        fields=("username", "password"),
        allow_environment=True,
        allow_override=True,
    )
    assert opted_in.allow_environment is True
    assert opted_in.allow_override is True


def test_module_knows_no_provider_or_field_literal() -> None:
    source = Path(auth.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    literals = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    providers = ("example", "sample", "mini", "pilot", "dal", "alpha", "live")
    fields = ("username", "password", "token", "api_key", "secret")
    for name in providers + fields:
        assert name not in literals
        assert name.upper() not in literals
    lowered = source.casefold()
    for provider in providers:
        assert f"joseph_{provider}_" not in lowered


def test_repeated_identical_declaration_is_idempotent() -> None:
    first = auth.AuthDeclaration(provider="example", fields=("username", "password"))
    second = auth.AuthDeclaration(provider="example", fields=("username", "password"))
    assert first == second
    assert first.disagreeing_keys(second) == ()
    registry = env.Registry()
    registry.reserve(first.provider, first.prefix)
    registry.reserve(second.provider, second.prefix)
    assert registry.finalize() == ()


def test_disagreeing_fields_name_the_disagreeing_keys() -> None:
    first = auth.AuthDeclaration(provider="example", fields=("username", "password"))
    second = auth.AuthDeclaration(provider="example", fields=("username", "token"))
    assert first.disagreeing_keys(second) == ("JOSEPH_EXAMPLE_PASSWORD", "JOSEPH_EXAMPLE_TOKEN")
    assert second.disagreeing_keys(first) == ("JOSEPH_EXAMPLE_TOKEN", "JOSEPH_EXAMPLE_PASSWORD")


def test_disagreeing_source_rules_name_the_declaration_keys() -> None:
    first = auth.AuthDeclaration(provider="example", fields=("username", "password"))
    second = auth.AuthDeclaration(
        provider="example", fields=("username", "password"), allow_environment=True
    )
    assert first.disagreeing_keys(second) == ("JOSEPH_EXAMPLE_USERNAME", "JOSEPH_EXAMPLE_PASSWORD")


def test_unrelated_providers_are_not_compared() -> None:
    first = auth.AuthDeclaration(provider="example", fields=("username",))
    second = auth.AuthDeclaration(provider="other", fields=("username",))
    assert first.disagreeing_keys(second) is None
    assert second.disagreeing_keys(first) is None


@pytest.mark.parametrize("provider", ["Example", "example_pro", "1example", "", "ex ample"])
def test_invalid_provider_names_are_rejected(provider: str) -> None:
    with pytest.raises(ValueError):
        auth.AuthDeclaration(provider=provider, fields=("username",))


def test_invalid_provider_error_names_the_provider_without_values() -> None:
    with pytest.raises(ValueError) as caught:
        auth.AuthDeclaration(provider="1example", fields=("username",))
    assert "1example" in str(caught.value)


@pytest.mark.parametrize("field", ["Username", "user name", "user-name", "1field", ""])
def test_invalid_field_names_are_rejected(field: str) -> None:
    with pytest.raises(ValueError):
        auth.AuthDeclaration(provider="example", fields=(field,))


def test_invalid_field_error_names_the_field() -> None:
    with pytest.raises(ValueError) as caught:
        auth.AuthDeclaration(provider="example", fields=("username", "user name"))
    assert "user name" in str(caught.value)


def test_empty_field_set_is_rejected() -> None:
    with pytest.raises(ValueError):
        auth.AuthDeclaration(provider="example", fields=())


def test_duplicate_fields_are_rejected_by_name() -> None:
    with pytest.raises(ValueError) as caught:
        auth.AuthDeclaration(provider="example", fields=("username", "password", "username"))
    assert "username" in str(caught.value)


def test_override_requires_environment_opt_in() -> None:
    with pytest.raises(ValueError) as caught:
        auth.AuthDeclaration(provider="example", fields=("username",), allow_override=True)
    assert "example" in str(caught.value)


def test_field_sequence_is_normalized() -> None:
    declaration = auth.AuthDeclaration(provider="example", fields=("username",))
    from_list = auth.AuthDeclaration(provider="example", fields=["username"])  # type: ignore[arg-type]
    assert from_list == declaration
    assert from_list.fields == ("username",)


def test_public_surface_is_exported() -> None:
    import joseph_api

    assert joseph_api.AuthDeclaration is auth.AuthDeclaration
    assert "AuthDeclaration" in joseph_api.__all__
