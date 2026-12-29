import os
import subprocess
from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def list_paths_with_ranges(atlas: Atlas, folder: Path) -> set[str]:
    """The path of each range that waits for marks, relative to the folder."""
    return {
        Path(str(atlas("read_range", range=each)["path"])).relative_to(folder).as_posix()
        for each in atlas("list_pending_ranges", root_folder=str(folder))["unmarked"]
    }


def test_ingest_cuts_each_text_file_that_is_not_ignored_into_ranges(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a folder with a text file, a file that is not text and a file that `.gitignore` names.
    Act: ingest the folder.
    Assert: the text files that are not ignored have ranges. The other two files have none.
    """
    (folder / "logo.png").write_bytes(b"\xff\xd8\x00")
    (folder / ".gitignore").write_text("secret.txt\n")
    (folder / "secret.txt").write_text("a password")

    ingested = atlas("ingest_location", root_folder=str(folder))

    assert ingested == {"files": 3, "new_ranges": 2}
    assert list_paths_with_ranges(atlas, folder) == {".gitignore", "docs/orders.md"}


def test_a_file_with_a_nul_byte_is_not_text(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a folder with a text file and a file whose bytes are UTF-8 and have a NUL byte.
    Act: ingest the folder.
    Assert: the text file has ranges and the file with the NUL byte has none.
    """
    (folder / "table.dat").write_bytes(b"orders\x00customers\n")

    atlas("ingest_location", root_folder=str(folder))

    assert list_paths_with_ranges(atlas, folder) == {"docs/orders.md"}


def test_ingest_of_a_repository_takes_tracked_and_new_files(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a git repository with a tracked file, a new file, an ignored file and a tracked file that is deleted.
    Act: ingest the repository.
    Assert: the tracked file and the new file have ranges, and no other file has.
    """
    (folder / "gone.md").write_text("gone")
    subprocess.run(["git", "init", "--quiet", folder], check=True)
    subprocess.run(["git", "-C", folder, "add", "."], check=True)
    (folder / "gone.md").unlink()
    (folder / "new.md").write_text("new")
    (folder / ".git" / "info" / "exclude").write_text("ignored.md\n")
    (folder / "ignored.md").write_text("ignored")

    atlas("ingest_location", root_folder=str(folder))

    assert list_paths_with_ranges(atlas, folder) == {"docs/orders.md", "new.md"}


def test_ingest_of_a_missing_root_folder_fails(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a path where nothing is.
    Act: ingest it.
    Assert: the call fails and names the path.
    """
    with pytest.raises(ToolError, match="missing"):
        atlas("ingest_location", root_folder=str(folder / "missing"))


@pytest.mark.skipif(os.geteuid() == 0, reason="root opens every file")
def test_ingest_skips_a_file_that_it_cannot_open(atlas: Atlas, folder: Path) -> None:
    """
    Arrange: a text file, and a file that this user may not read.
    Act: ingest the folder.
    Assert: the reply counts the text file only, and the other file is not in the inventory.
    """
    (folder / "closed.md").write_text("closed")
    (folder / "closed.md").chmod(0)

    ingested = atlas("ingest_location", root_folder=str(folder))

    assert ingested == {"files": 1, "new_ranges": 1}
    assert list_paths_with_ranges(atlas, folder) == {"docs/orders.md"}
