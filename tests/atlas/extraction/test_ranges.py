from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import TEXT, Atlas


def test_a_read_gives_the_text_of_a_range(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a surveyed folder with one text file.
    Act: list the ranges and read the one that waits for marks.
    Assert: the reply has the R id, the mark stage, the path, the first line and the text.
    """
    atlas("list_inventory", location=str(folder))
    listed = atlas("list_ranges")

    read = atlas("read_range", range="R1")

    assert listed == {"unmarked": ["R1"], "unresolved": [], "done": 0}
    assert read == {
        "range": "R1",
        "stage": "mark",
        "path": str(folder / "docs" / "orders.md"),
        "line": 1,
        "text": TEXT,
        "items": [],
    }


def test_an_unknown_range_fails(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a surveyed folder with one range.
    Act: read a range with an id of no range.
    Assert: the call fails and names the id.
    """
    with pytest.raises(ToolError, match="R99 is not a range"):
        atlas("read_range", range="R99")


def test_a_read_at_the_resolve_stage_gives_the_undecided_items(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the resolve stage with one marked name.
    Act: read the range.
    Assert: the reply has the resolve stage and the undecided item.
    """
    atlas("mark", range=range_id, directives=["text=SalesOrderHeader"])
    atlas("commit", range=range_id)

    read = atlas("read_range", range=range_id)

    assert read["stage"] == "resolve"
    assert [item["quotes"] for item in read["items"]] == [["SalesOrderHeader"]]


def test_a_commit_fails_when_an_item_has_no_decision(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the resolve stage with three items, one of them decided.
    Act: commit.
    Assert: the call fails, the error names the two undecided items, and the range stays at the resolve stage.
    """
    atlas("mark", range=range_id, directives=["text=SalesOrderHeader", "text=customer_account", "text=joins"])
    atlas("commit", range=range_id)
    create = {"kind": "create", "item": "M1", "label": "header", "description": "a table"}
    resolved = atlas("resolve", range=range_id, decisions=[create])

    with pytest.raises(ToolError) as refused:
        atlas("commit", range=range_id)

    assert resolved["undecided"] == ["M2", "M3"]
    assert str(refused.value) == f"{range_id} has no decision for M2, M3. It stays at stage resolve"
    assert atlas("list_ranges") == {"unmarked": [], "unresolved": [range_id], "done": 0}


def test_a_commit_closes_each_stage_when_every_item_has_a_decision(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the mark stage with one marked name.
    Act: commit, decide the item, and commit again.
    Assert: the first reply has the resolve stage and the second reply has the done stage.
    """
    atlas("mark", range=range_id, directives=["text=SalesOrderHeader"])

    marked = atlas("commit", range=range_id)
    create = {"kind": "create", "item": "M1", "label": "header", "description": "a table"}
    atlas("resolve", range=range_id, decisions=[create])
    resolved = atlas("commit", range=range_id)

    assert marked == {"range": range_id, "stage": "resolve"}
    assert resolved == {"range": range_id, "stage": "done"}


def test_a_finished_range_is_done(atlas: Atlas, finished: dict[str, str]) -> None:
    """
    Arrange: a range with every item decided and both stages committed.
    Act: list the ranges and commit the range again.
    Assert: the range is done, no range has work, and the commit is refused with the id and the stage of the range.
    """
    assert atlas("list_ranges") == {"unmarked": [], "unresolved": [], "done": 1}
    with pytest.raises(ToolError) as refused:
        atlas("commit", range="R1")

    assert str(refused.value) == "R1 is at stage done. It has no stage to close"
