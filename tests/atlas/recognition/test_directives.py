import pytest

from agent_skills_mcp.atlas.recognition.directives import Directive, TextPlace, find_directive_places
from tests.atlas.conftest import TEXT


@pytest.mark.parametrize(
    ("sent", "parsed"),
    [
        ("text=orders", (None, "orders", None, None)),
        ("text=has%20-,orders", ("has ", "orders", None, None)),
        ("text=The,table", (None, "The", "table", None)),
        ("text=Each%20-,customer,account,-%20has", ("Each ", "customer", "account", " has")),
        ("text=well%2Dknown,-%2C", (None, "well-known", None, ",")),
    ],
)
def test_a_directive_has_up_to_four_decoded_terms(
    sent: str, parsed: tuple[str | None, str, str | None, str | None]
) -> None:
    """
    Arrange: a Text Directive.
    Act: parse it.
    Assert: each term is percent-decoded and a term that is left out is None.
    """
    terms = Directive(sent).terms

    assert (terms.prefix, terms.start, terms.end, terms.suffix) == parsed


@pytest.mark.parametrize(
    ("directive", "quotes"),
    [
        ("text=customer", ["customer", "customer"]),
        ("text=Each%20-,customer", ["customer"]),
        ("text=customer,-_account", ["customer"]),
        ("text=The,table", ["The customer_account table"]),
        ("text=Each%20-,customer,account,-%20has", ["customer account"]),
        ("text=joins%20-,Sales,Header", ["SalesOrderHeader"]),
        ("text=invoice", []),
    ],
)
def test_a_directive_matches_each_place_that_its_terms_allow(directive: str, quotes: list[str]) -> None:
    """
    Arrange: a text and a directive.
    Act: find the places of the directive.
    Assert: the prefix and the suffix choose the place, and an end term makes the match run to it.
    """
    places = find_directive_places(TEXT, Directive(directive))

    assert [TEXT[place.start : place.stop] for place in places] == quotes


def test_a_place_counts_code_points() -> None:
    """
    Arrange: a text with a character outside the basic plane before the name.
    Act: find the name.
    Assert: the place counts that character as one.
    """
    places = find_directive_places("😀 orders", Directive("text=orders"))

    assert places == [TextPlace(start=2, stop=8)]
