from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def test_a_mark_gives_one_mention_per_name(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range with `Orders` and `orders` in its text.
    Act: mark both places.
    Assert: the reply has one mention with both quotes.
    """
    marked = atlas("mark_range", range=range_id, directives=["text=Orders", "text=has%20-,orders"])

    assert [(mention["id"], mention["quotes"]) for mention in marked["mentions"]] == [("M1", ["Orders", "orders"])]


def test_the_quotes_of_a_mention_are_a_set(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range with `customer` in two places.
    Act: mark both places.
    Assert: the reply has one mention, and the mention has the quote one time.
    """
    marked = atlas("mark_range", range=range_id, directives=["text=The%20-,customer", "text=Each%20-,customer"])

    assert [mention["quotes"] for mention in marked["mentions"]] == [["customer"]]


def test_one_directive_that_does_not_match_one_place_fails_the_whole_mark(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range where `customer` is in two places and `invoice` is in none.
    Act: mark both and one name that matches one place.
    Assert: the call fails, the error names both directives and not the third, and the range has no mention.
    """
    with pytest.raises(ToolError) as refused:
        atlas("mark_range", range=range_id, directives=["text=customer", "text=invoice", "text=SalesOrderHeader"])

    assert str(refused.value).splitlines() == [
        "text=customer is ambiguous. Add a prefix or a suffix so that it matches one place",
        "text=invoice is not found in the range. A directive must match exactly one place",
    ]
    assert atlas("read_range", range=range_id)["mentions"] == []


def test_a_second_mark_of_one_place_changes_nothing(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range with one marked name.
    Act: mark the same place again and finish the range.
    Assert: the mention is the same and the entity is mentioned in one place.
    """
    first = atlas("mark_range", range=range_id, directives=["text=SalesOrderHeader"])

    second = atlas("mark_range", range=range_id, directives=["text=SalesOrderHeader"])

    assert second == first
    atlas("commit", range=range_id)
    resolved = atlas(
        "resolve",
        range=range_id,
        resolutions=[{"kind": "create", "mention": "M1", "label": "header", "description": "a table"}],
    )
    assert len(atlas("get_mentions", entities=[resolved["resolved"][0]["entity"]])["result"]) == 1


@pytest.mark.parametrize(
    "directive", ["customer_account", "text=", "text=a,b,c,d,e", "text=well-known", "text=%20name"]
)
def test_a_directive_of_another_form_is_refused(atlas: Atlas, range_id: str, directive: str) -> None:
    """
    Arrange: a range.
    Act: mark with a directive that is not in the form, or whose text begins with white space.
    Assert: the call fails at that directive.
    """
    with pytest.raises(ToolError, match=r"^directives\[0\] is "):
        atlas("mark_range", range=range_id, directives=[directive])


def test_the_resolve_stage_takes_no_marks(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range whose mark stage is committed.
    Act: mark a name.
    Assert: the call fails and names the stage.
    """
    atlas("commit", range=range_id)

    with pytest.raises(ToolError, match="stage resolve"):
        atlas("mark_range", range=range_id, directives=["text=SalesOrderHeader"])


def test_a_mention_gets_the_entities_with_a_similar_name_as_candidates(
    atlas: Atlas, folder: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: an entity `customer_account`, and a new file that says `CustomerAccounts`.
    Act: mark that name.
    Assert: the entity is a candidate of the mention.
    """
    (folder / "new.md").write_text("CustomerAccounts are synced nightly.\n")
    atlas("ingest_location", root_folder=str(folder))
    (new,) = atlas("list_ranges")["unmarked"]

    marked = atlas("mark_range", range=new, directives=["text=CustomerAccounts"])

    assert finished["customer_account"] in [candidate["id"] for candidate in marked["mentions"][0]["candidates"]]
