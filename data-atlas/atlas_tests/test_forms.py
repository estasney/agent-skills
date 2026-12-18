import pytest

from data_atlas.forms import form, tokens


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("customer_id", ["customer", "id"]),
        ("customerId", ["customer", "Id"]),
        ("HTTPServer.port", ["HTTP", "Server", "port"]),
        ("order-total amount", ["order", "total", "amount"]),
    ],
)
def test_identifier_tokenizer_splits_on_separators_and_case(value: str, expected: list[str]) -> None:
    """
    Arrange: a name written in one identifier style.
    Act: split it with the identifier tokenizer.
    Assert: the tokens split on dots, underscores, other separators and camelCase boundaries.
    """
    assert list(tokens(value)) == expected, f"{value!r} split into {tokens(value)}"


@pytest.mark.parametrize(
    ("first", "second", "strength", "expected"),
    [
        ("Customer ID", "customer_id", "secondary", "equal"),
        ("customerId", "CUSTOMER_ID", "secondary", "equal"),
        ("résumé", "resume", "secondary", "different"),
        ("résumé", "resume", "primary", "equal"),
        ("Abc", "abc", "tertiary", "different"),
    ],
)
def test_token_forms_compare_at_the_collation_strength(
    monkeypatch: pytest.MonkeyPatch, first: str, second: str, strength: str, expected: str
) -> None:
    """
    Arrange: two names and a collation strength setting.
    Act: compute the token form of each.
    Assert: the forms are equal when their tokens compare equal at that strength, and differ otherwise.
    """
    monkeypatch.setenv("DATA_ATLAS_COLLATION_STRENGTH", strength)
    found = "equal" if form(first) == form(second) else "different"
    assert found == expected, f"{first!r} and {second!r} at {strength} are {found}"


@pytest.mark.parametrize(
    ("setting", "value"),
    [("DATA_ATLAS_COLLATION_STRENGTH", "loose"), ("DATA_ATLAS_TOKENIZER", "words")],
)
def test_an_unknown_setting_value_is_refused(monkeypatch: pytest.MonkeyPatch, setting: str, value: str) -> None:
    """
    Arrange: a tokenizer or collation strength setting with a value the server does not know.
    Act: compute a token form.
    Assert: it raises ValueError that names the setting.
    """
    monkeypatch.setenv(setting, value)
    with pytest.raises(ValueError, match=setting):
        form(value)
