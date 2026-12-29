from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import TEXT, Atlas


def test_a_second_ingest_of_an_unchanged_folder_changes_nothing(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: an ingested folder.
    Act: ingest it again.
    Assert: the second reply has no new ranges, and there is still one range.
    """
    atlas("ingest_location", root_folder=str(folder))

    second = atlas("ingest_location", root_folder=str(folder))

    assert second == {"files": 1, "new_ranges": 0}
    assert atlas("list_pending_ranges", root_folder=str(folder)) == {"unmarked": ["R1"], "unresolved": [], "done": 0}


def test_a_changed_file_gets_new_ranges_and_keeps_its_mentions(
    atlas: Atlas, folder: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: a file whose range is done.
    Act: change the file and ingest again.
    Assert: one new range waits and the done range no longer counts.
    The mention from the earlier content stays, with its file, its line and its quote.
    """
    path = folder / "docs" / "orders.md"
    path.write_text("A new text about invoices.\n")

    atlas("ingest_location", root_folder=str(folder))

    assert atlas("list_pending_ranges", root_folder=str(folder)) == {"unmarked": ["R2"], "unresolved": [], "done": 0}
    assert atlas("read_range", range="R2")["text"] == "A new text about invoices.\n"
    assert atlas("get_mentions", entities=[finished["orders"]])["result"] == [
        {"entity": finished["orders"], "mention": "M4", "file": str(path), "line": 3, "quote": "orders"}
    ]


def test_a_file_back_at_an_earlier_content_gets_no_new_ranges(
    atlas: Atlas, folder: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: a file whose range is done, changed and ingested.
    Act: write the first content again and ingest.
    Assert: the done range counts again and nothing waits, so the first content is not cut a second time.
    The done range has the text of the first content, and the range of the second content cannot be read.
    """
    (folder / "docs" / "orders.md").write_text("A new text about invoices.\n")
    atlas("ingest_location", root_folder=str(folder))
    (folder / "docs" / "orders.md").write_text(TEXT)

    atlas("ingest_location", root_folder=str(folder))

    assert atlas("list_pending_ranges", root_folder=str(folder)) == {"unmarked": [], "unresolved": [], "done": 1}
    assert atlas("read_range", range="R1")["text"] == TEXT
    with pytest.raises(ToolError, match="R2 is not a range"):
        atlas("read_range", range="R2")


def test_a_file_that_is_gone_leaves_the_work_and_keeps_its_records(
    atlas: Atlas, folder: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: an ingested folder with one file, finished and linked to an entity.
    Act: delete the file and ingest again.
    Assert: no range waits, its range cannot be read, and its link to an entity stays.
    """
    path = folder / "docs" / "orders.md"
    atlas("edit_entity", entity=finished["orders"], change={"kind": "link_files", "files": [str(path)]})
    path.unlink()

    atlas("ingest_location", root_folder=str(folder))

    assert atlas("list_pending_ranges", root_folder=str(folder)) == {"unmarked": [], "unresolved": [], "done": 0}
    with pytest.raises(ToolError, match="R1 is not a range"):
        atlas("read_range", range="R1")
    [found] = atlas("get_entities", entities=[finished["orders"]])["result"]
    assert [file["path"] for file in found["files"]] == [str(path)]


def test_an_ingest_leaves_the_files_of_a_folder_with_a_longer_name(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: two ingested root folders, where the name of one starts with the name of the other.
    Act: delete the file of the folder with the shorter name and ingest that folder again.
    Assert: the range of the other folder still waits, and the range of the deleted file does not.
    """
    longer = folder.with_name(f"{folder.name}2")
    longer.mkdir()
    (longer / "invoices.md").write_text("Each invoice has lines.\n")
    atlas("ingest_location", root_folder=str(folder))
    atlas("ingest_location", root_folder=str(longer))
    (folder / "docs" / "orders.md").unlink()

    atlas("ingest_location", root_folder=str(folder))

    assert atlas("list_pending_ranges", root_folder=str(longer)) == {"unmarked": ["R2"], "unresolved": [], "done": 0}
    assert atlas("list_pending_ranges", root_folder=str(folder)) == {"unmarked": [], "unresolved": [], "done": 0}
