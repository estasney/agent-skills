import os
import subprocess
from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from agent_skills_mcp.atlas.inventory import FileContent, cut_text_into_ranges
from tests.atlas.conftest import TEXT, Atlas


def list_paths_with_ranges(atlas: Atlas, folder: Path) -> set[str]:
    """The path of each range that waits for marks, relative to the folder."""
    return {
        Path(str(atlas("read_range", range=each)["path"])).relative_to(folder).as_posix()
        for each in atlas("list_ranges")["to_mark"]
    }


def test_survey_cuts_each_text_file_that_is_not_ignored_into_ranges(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a folder with a text file, a file that is not text and a file that `.gitignore` names.
    Act: survey the folder.
    Assert: the text files that are not ignored have ranges. The other two files have none.
    """
    (folder / "logo.png").write_bytes(b"\xff\xd8\x00")
    (folder / ".gitignore").write_text("secret.txt\n")
    (folder / "secret.txt").write_text("a password")

    survey = atlas("list_inventory", location=str(folder))

    assert survey == {"unopened": []}
    assert list_paths_with_ranges(atlas, folder) == {".gitignore", "docs/orders.md"}


def test_survey_of_a_repository_takes_tracked_and_new_files(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a git repository with a tracked file, a new file, an ignored file and a tracked file that is deleted.
    Act: survey the repository.
    Assert: the tracked file and the new file have ranges, and no other file has.
    """
    (folder / "gone.md").write_text("gone")
    subprocess.run(["git", "init", "--quiet", folder], check=True)
    subprocess.run(["git", "-C", folder, "add", "."], check=True)
    (folder / "gone.md").unlink()
    (folder / "new.md").write_text("new")
    (folder / ".git" / "info" / "exclude").write_text("ignored.md\n")
    (folder / "ignored.md").write_text("ignored")

    atlas("list_inventory", location=str(folder))

    assert list_paths_with_ranges(atlas, folder) == {"docs/orders.md", "new.md"}


def test_survey_of_a_missing_location_fails(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a path where nothing is.
    Act: survey it.
    Assert: the call fails and names the path.
    """
    with pytest.raises(ToolError, match="missing"):
        atlas("list_inventory", location=str(folder / "missing"))


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens every file")
def test_survey_names_a_file_that_it_cannot_open(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a file that this user may not read.
    Act: survey the folder.
    Assert: the file is in `unopened` and not in the inventory.
    """
    (folder / "closed.md").write_text("closed")
    (folder / "closed.md").chmod(0)

    survey = atlas("list_inventory", location=str(folder))

    assert survey == {"unopened": ["closed.md"]}
    assert list_paths_with_ranges(atlas, folder) == {"docs/orders.md"}


def test_a_second_survey_of_an_unchanged_folder_changes_nothing(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a surveyed folder.
    Act: survey it again.
    Assert: there is still one range.
    """
    atlas("list_inventory", location=str(folder))

    atlas("list_inventory", location=str(folder))

    assert atlas("list_ranges") == {"to_mark": ["R1"], "to_resolve": [], "done": 0}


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

    assert atlas("list_ranges") == {"to_mark": ["R2"], "to_resolve": [], "done": 0}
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

    assert atlas("list_ranges") == {"to_mark": [], "to_resolve": [], "done": 1}


def test_a_file_that_is_gone_leaves_the_work_and_keeps_its_records(
    atlas: Atlas, folder: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: a surveyed folder with one file, finished and linked to an entity.
    Act: delete the file and survey again.
    Assert: no range waits, its range cannot be read, and its link to an entity stays.
    """
    path = folder / "docs" / "orders.md"
    atlas("edit_entity", entity=finished["orders"], change={"files": [str(path)]})
    path.unlink()

    atlas("list_inventory", location=str(folder))

    assert atlas("list_ranges") == {"to_mark": [], "to_resolve": [], "done": 0}
    with pytest.raises(ToolError, match="R1 is not a range"):
        atlas("read_range", range="R1")
    [found] = atlas("get_entities", entities=[finished["orders"]])["result"]
    assert [file["path"] for file in found["files"]] == [str(path)]


@pytest.mark.parametrize(
    ("text", "size", "cut"),
    [
        ("one\ntwo\nthree\n", 8, ["one\ntwo\n", "three\n"]),
        ("one\ntwo\n", 100, ["one\ntwo\n"]),
        ("abcdefgh\nij\n", 5, ["abcde", "fgh\n", "ij\n"]),
        ("", 5, []),
    ],
)
def test_a_range_ends_at_its_last_line_end_within_the_size(text: str, size: int, cut: list[str]) -> None:
    """
    Arrange: a text and a range size.
    Act: cut the text into ranges.
    Assert: each range ends at a line end, and a line longer than the size is cut at the size.
    """
    ranges = cut_text_into_ranges(FileContent(hash="h", text=text), size)

    assert [each.text for each in ranges] == cut
    assert [each.start for each in ranges] == [text.index(part) for part in cut]


def test_a_range_knows_the_line_where_it_starts() -> None:
    """
    Arrange: a text of three lines and a size that holds two.
    Act: cut the text into ranges.
    Assert: the second range starts at line 3.
    """
    ranges = cut_text_into_ranges(FileContent(hash="h", text="one\ntwo\nthree\n"), 8)

    assert [each.line for each in ranges] == [1, 3]
