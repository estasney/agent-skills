import pytest

from agent_skills_mcp.atlas.names import normalize_name
from agent_skills_mcp.atlas.recognition.directives import Directive
from agent_skills_mcp.atlas.recognition.marks import Mark, find_marks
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
    Act: find the marks of the directive.
    Assert: the prefix and the suffix choose the place, and an end term makes the match run to it.
    """
    marks = find_marks(TEXT, 0, Directive(directive))

    assert [TEXT[mark.start : mark.stop] for mark in marks] == quotes


def test_a_mark_counts_code_points_from_the_start_of_the_content() -> None:
    """
    Arrange: the text of a range that starts at offset 40 of its content.
    It has a character outside the basic plane before the name.
    Act: find the name.
    Assert: the mark counts that character as one, adds the start of the range, and has the normalized name.
    """
    marks = find_marks("😀 Orders", 40, Directive("text=Orders"))

    assert marks == [Mark(normalized_name=normalize_name("orders"), start=42, stop=48)]
