from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import TEXT, Atlas


def test_a_read_gives_the_text_of_a_range(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: an ingested folder with one text file.
    Act: list the pending ranges and read the one that waits for marks.
    Assert: the reply has the R id, the mark stage, the path, the first line and the text.
    """
    atlas("ingest_location", root_folder=str(folder))
    listed = atlas("list_pending_ranges", root_folder=str(folder))

    read = atlas("read_range", range="R1")

    assert listed == {"unmarked": ["R1"], "unresolved": [], "done": 0}
    assert read == {
        "range": "R1",
        "stage": "mark",
        "path": str(folder / "docs" / "orders.md"),
        "line": 1,
        "text": TEXT,
    }


def test_an_unknown_range_fails(atlas: Atlas, range_id: str) -> None:
    """
    Arrange: an ingested folder with one range.
    Act: read a range with an id of no range.
    Assert: the call fails and names the id.
    """
    with pytest.raises(ToolError, match="R99 is not a range"):
        atlas("read_range", range="R99")


def test_the_list_has_only_the_ranges_below_the_root_folder(atlas: Atlas, folder: Path, tmp_path: Path) -> None:
    """
    Arrange: two ingested folders. The name of the second one starts with the name of the first one.
    Act: list the pending ranges of each folder, and of the folder `docs` inside the first one.
    Assert: each list has only the ranges of the files below its folder.
    """
    other = tmp_path / f"{folder.name}-more"
    other.mkdir()
    (other / "notes.md").write_text("Notes about invoices.\n")
    atlas("ingest_location", root_folder=str(folder))
    atlas("ingest_location", root_folder=str(other))

    listed = [
        atlas("list_pending_ranges", root_folder=str(each))["unmarked"] for each in (folder, other, folder / "docs")
    ]

    assert listed == [["R1"], ["R2"], ["R1"]]
