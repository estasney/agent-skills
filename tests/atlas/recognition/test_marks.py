import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def test_the_reply_counts_the_marks_and_two_marks_of_one_name_are_one_mention(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range with `Orders` and `orders` in its text.
    Act: mark both places.
    Assert: the reply counts two marks, and the range has one mention with both quotes.
    """
    marked = atlas(
        "mark_range", marks={"range": range_id, "directives": ["text=Orders", "text=has%20-,orders"], "complete": True}
    )

    assert marked == {"marks_stored": 2}
    assert [
        (mention["id"], mention["quotes"]) for mention in atlas("list_unresolved_mentions", range=range_id)["result"]
    ] == [("M1", ["Orders", "orders"])]


def test_the_quotes_of_a_mention_are_a_set(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range with `customer` in two places.
    Act: mark both places.
    Assert: the range has one mention, and the mention has the quote one time.
    """
    atlas(
        "mark_range",
        marks={"range": range_id, "directives": ["text=The%20-,customer", "text=Each%20-,customer"], "complete": True},
    )

    assert [mention["quotes"] for mention in atlas("list_unresolved_mentions", range=range_id)["result"]] == [
        ["customer"]
    ]


def test_one_directive_that_does_not_match_one_place_fails_the_whole_mark(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range where `customer` is in two places and `invoice` is in none.
    Act: mark both and one name that matches one place.
    Assert: the call fails, the error names both directives and not the third, and the range has no mention.
    """
    with pytest.raises(ToolError) as refused:
        atlas(
            "mark_range",
            marks={
                "range": range_id,
                "directives": ["text=customer", "text=invoice", "text=SalesOrderHeader"],
                "complete": False,
            },
        )

    assert str(refused.value).splitlines() == [
        "text=invoice is not found in the range. A directive must match exactly one place",
        "text=customer is ambiguous. Add a prefix or a suffix so that it matches one place",
    ]
    assert atlas("list_unresolved_mentions", range=range_id)["result"] == []


def test_a_second_mark_of_one_place_changes_nothing(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range with one marked name.
    Act: mark the same place again, and resolve the mention.
    Assert: the range has one mention, and its entity is mentioned in one place.
    """
    atlas("mark_range", marks={"range": range_id, "directives": ["text=SalesOrderHeader"], "complete": False})

    atlas("mark_range", marks={"range": range_id, "directives": ["text=SalesOrderHeader"], "complete": True})

    [header] = atlas("create_entities", entities=[{"label": "header", "description": "a table"}])["entities_created"]
    resolved = atlas("resolve_mentions", range=range_id, resolutions=[{"mention": "M1", "entity": header["id"]}])
    assert resolved == {"unresolved_mentions": []}
    assert len(atlas("get_mentions", entities=[header["id"]])["result"]) == 1


@pytest.mark.parametrize(
    "directive", ["customer_account", "text=", "text=a,b,c,d,e", "text=well-known", "text=%20name"]
)
def test_a_directive_of_another_form_is_refused(atlas: Atlas, range_id: str, directive: str) -> None:
    """
    Arrange: a range.
    Act: mark with a directive that is not in the form, or whose text begins with white space.
    Assert: the call fails at that directive.
    """
    with pytest.raises(ToolError, match=r"^marks\.directives\[0\] is "):
        atlas("mark_range", marks={"range": range_id, "directives": [directive], "complete": False})


def test_a_call_with_an_empty_list_of_directives_is_refused(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range.
    Act: mark with an empty list of directives.
    Assert: the call fails at the argument. A range with no name takes null.
    """
    with pytest.raises(ToolError, match=r"^marks\.directives"):
        atlas("mark_range", marks={"range": range_id, "directives": [], "complete": True})


def test_the_resolve_stage_takes_no_marks(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range whose marks are complete.
    Act: mark a name.
    Assert: the call fails and names the stage.
    """
    atlas("mark_range", marks={"range": range_id, "directives": ["text=customer_account"], "complete": True})

    with pytest.raises(ToolError, match="stage resolve"):
        atlas("mark_range", marks={"range": range_id, "directives": ["text=SalesOrderHeader"], "complete": True})
