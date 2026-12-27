from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import TEXT, Atlas


def test_a_second_survey_of_an_unchanged_folder_changes_nothing(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a surveyed folder.
    Act: survey it again.
    Assert: there is still one range.
    """
    atlas("list_inventory", location=str(folder))

    atlas("list_inventory", location=str(folder))

    assert atlas("list_ranges") == {"unmarked": ["R1"], "unresolved": [], "done": 0}


def test_a_changed_file_gets_new_ranges_and_keeps_its_mentions(
    atlas: Atlas, folder: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: a file whose range is done.
    Act: change the file and survey again.
    Assert: one new range waits, the done range no longer counts, and the old mentions stay.
    """
    (folder / "docs" / "orders.md").write_text("A new text about invoices.\n")

    atlas("list_inventory", location=str(folder))

    assert atlas("list_ranges") == {"unmarked": ["R2"], "unresolved": [], "done": 0}
    assert atlas("read_range", range="R2")["text"] == "A new text about invoices.\n"
    assert len(atlas("get_mentions", entities=[finished["orders"]])["result"]) == 1


def test_a_file_back_at_an_earlier_content_gets_no_new_ranges(
    atlas: Atlas, folder: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: a file whose range is done, changed and surveyed.
    Act: write the first content again and survey.
    Assert: the done range counts again and nothing waits.
    """
    (folder / "docs" / "orders.md").write_text("A new text about invoices.\n")
    atlas("list_inventory", location=str(folder))
    (folder / "docs" / "orders.md").write_text(TEXT)

    atlas("list_inventory", location=str(folder))

    assert atlas("list_ranges") == {"unmarked": [], "unresolved": [], "done": 1}


def test_a_file_that_is_gone_leaves_the_work_and_keeps_its_records(
    atlas: Atlas, folder: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: a surveyed folder with one file, finished and linked to an entity.
    Act: delete the file and survey again.
    Assert: no range waits, its range cannot be read, and its link to an entity stays.
    """
    path = folder / "docs" / "orders.md"
    atlas("edit_entity", entity=finished["orders"], change={"kind": "link_files", "files": [str(path)]})
    path.unlink()

    atlas("list_inventory", location=str(folder))

    assert atlas("list_ranges") == {"unmarked": [], "unresolved": [], "done": 0}
    with pytest.raises(ToolError, match="R1 is not a range"):
        atlas("read_range", range="R1")
    [found] = atlas("get_entities", entities=[finished["orders"]])["result"]
    assert [file["path"] for file in found["files"]] == [str(path)]
