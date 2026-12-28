from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import TEXT, Atlas


def test_a_read_gives_the_text_of_a_range(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: an ingested folder with one text file.
    Act: list the ranges and read the one that waits for marks.
    Assert: the reply has the R id, the mark stage, the path, the first line and the text.
    """
    atlas("ingest_location", root_folder=str(folder))
    listed = atlas("list_ranges")

    read = atlas("read_range", range="R1")

    assert listed == {"unmarked": ["R1"], "unresolved": [], "done": 0}
    assert read == {
        "range": "R1",
        "stage": "mark",
        "path": str(folder / "docs" / "orders.md"),
        "line": 1,
        "text": TEXT,
        "mentions": [],
    }


def test_an_unknown_range_fails(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: an ingested folder with one range.
    Act: read a range with an id of no range.
    Assert: the call fails and names the id.
    """
    with pytest.raises(ToolError, match="R99 is not a range"):
        atlas("read_range", range="R99")


def test_a_read_at_the_resolve_stage_gives_the_unresolved_mentions(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: a range at the resolve stage with one marked name.
    Act: read the range.
    Assert: the reply has the resolve stage and the unresolved mention.
    """
    atlas("mark_range", range=range_id, directives=["text=SalesOrderHeader"])
    atlas("commit", range=range_id)

    read = atlas("read_range", range=range_id)

    assert read["stage"] == "resolve"
    assert [mention["quotes"] for mention in read["mentions"]] == [["SalesOrderHeader"]]
