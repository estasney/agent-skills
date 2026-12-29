from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def test_a_range_takes_marks_until_a_call_says_that_they_are_complete(
    atlas: Atlas, folder: Path, range_id: str
) -> None:
    """
    Arrange: a range at the mark stage.
    Act: mark one name with partial marks, then a second name with complete marks.
    Assert: the range waits for marks after the first call and for resolutions after the second call.
    """
    atlas("mark_range", marks={"range": range_id, "directives": ["text=SalesOrderHeader"], "complete": False})
    partial = atlas("list_pending_ranges", root_folder=str(folder))

    atlas("mark_range", marks={"range": range_id, "directives": ["text=customer_account"], "complete": True})

    assert partial == {"unmarked": [range_id], "unresolved": [], "done": 0}
    assert atlas("list_pending_ranges", root_folder=str(folder)) == {
        "unmarked": [],
        "unresolved": [range_id],
        "done": 0,
    }


def test_a_range_is_done_when_its_last_mention_gets_an_entity(atlas: Atlas, folder: Path, range_id: str) -> None:
    """
    Arrange: a range at the resolve stage with two mentions, and one entity.
    Act: resolve one mention, then the other.
    Assert: the first reply has the M id that is still unresolved and the range stays at the resolve stage.
    The second reply has no M id and the range is done.
    """
    atlas(
        "mark_range",
        marks={"range": range_id, "directives": ["text=SalesOrderHeader", "text=customer_account"], "complete": True},
    )
    [header] = atlas("create_entities", entities=[{"label": "header", "description": "a table"}])["entities_created"]

    first = atlas("resolve_mentions", range=range_id, resolutions=[{"mention": "M1", "entity": header["id"]}])
    between = atlas("list_pending_ranges", root_folder=str(folder))
    second = atlas("resolve_mentions", range=range_id, resolutions=[{"mention": "M2", "entity": header["id"]}])

    assert (first, between) == ({"unresolved_mentions": ["M2"]}, {"unmarked": [], "unresolved": [range_id], "done": 0})
    assert second == {"unresolved_mentions": []}
    assert atlas("list_pending_ranges", root_folder=str(folder)) == {"unmarked": [], "unresolved": [], "done": 1}


def test_a_range_with_no_name_is_done_when_its_marks_are_complete(atlas: Atlas, folder: Path, range_id: str) -> None:
    """
    Arrange: a range at the mark stage.
    Act: send null for the directives with partial marks, for this range and for an id of no range.
    Then send null with complete marks.
    Assert: both calls with partial marks fail at the arguments, before the server reads the range.
    The last call stores no mark and the range is done.
    """
    for sent_range in (range_id, "R99"):
        with pytest.raises(ToolError, match=r"^marks\.directives is null"):
            atlas("mark_range", marks={"range": sent_range, "directives": None, "complete": False})

    marked = atlas("mark_range", marks={"range": range_id, "directives": None, "complete": True})

    assert marked == {"marks_stored": 0}
    assert atlas("list_pending_ranges", root_folder=str(folder)) == {"unmarked": [], "unresolved": [], "done": 1}


def test_a_range_that_is_done_takes_no_mark_and_no_resolution(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: a range that is done.
    Act: mark a name, then resolve a mention.
    Assert: each call fails with the id and the stage of the range.
    """
    with pytest.raises(ToolError) as mark:
        atlas("mark_range", marks={"range": "R1", "directives": ["text=joins"], "complete": True})
    with pytest.raises(ToolError) as resolve:
        atlas("resolve_mentions", range="R1", resolutions=[{"mention": "M1", "entity": finished["orders"]}])

    assert str(mark.value) == "R1 is at stage done. It takes marks at stage mark only"
    assert str(resolve.value) == "R1 is at stage done. It takes resolutions at stage resolve only"
