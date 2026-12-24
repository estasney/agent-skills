import os
import unicodedata
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.errors.inventory import ClosedRules
from agent_skills_mcp.atlas.inventory import git
from agent_skills_mcp.atlas.inventory.disk import find_disk_paths, list_shadowed
from agent_skills_mcp.atlas.inventory.listing import list_entries, resolve_location
from agent_skills_mcp.atlas.models.inventory import Reason, Row, Tag
from agent_skills_mcp.atlas.tools.extraction import count_ranges, mark
from agent_skills_mcp.atlas.tools.inventory import tag_inventory

from .files import create_location, run_git, survey_files, write_files
from .ranges import lease_every_range, lease_next_range
from .reads import list_changes
from .tools import run_tool, survey_location

type Close = Callable[[Path], Callable[[], None]]


def commit_index(location: Path, entries: list[str], *, ignores_case: bool) -> None:
    run_git(location, "init", "-q")
    run_git(location, "config", "core.ignorecase", str(ignores_case).lower())
    run_git(location, "add", *entries)


@pytest.mark.parametrize(
    ("real", "typed"),
    [
        pytest.param("Users/Repo", "users/repo", id="letter-case"),
        pytest.param("cafe\u0301", "caf\u00e9", id="unicode-forms"),
    ],
)
@pytest.mark.parametrize(("entry", "text"), [("a.md", "alpha\n")])
def test_a_location_typed_in_other_letters_is_the_same_location(
    folded_path: Path, real: str, typed: str, entry: str, text: str
) -> None:
    """
    Arrange: a surveyed folder on a disk that ignores letter case and Unicode forms.
    Act: survey it and tag its file with the location typed in other letters.
    Assert: the second survey records no change, the tag completes the inventory, and the text is leased once.
    """
    location, database = write_files(folded_path / real, {entry: text}), folded_path / "atlas.sqlite3"
    first = survey_location(database, str(location))
    before = list_changes(database)

    second = survey_location(database, str(folded_path / typed))
    unchanged = list_changes(database)
    checked = run_tool(database, tag_inventory, str(folded_path / typed), [Tag(entry=entry, reason=Reason.DOC)])

    assert first == second
    assert unchanged == before
    assert checked.done
    assert [each.path for each in lease_every_range(database)] == [str(location / entry)]


@pytest.mark.parametrize(("folder", "database"), [("Repo", "Atlas.sqlite3")])
def test_a_survey_leaves_out_its_own_database_typed_in_other_letters(
    folded_path: Path, folder: str, database: str
) -> None:
    """
    Arrange: a folder that holds a file and the database, on a disk that ignores letter case.
    Act: list the folder, with the folder and the database typed in lower case.
    Assert: only the file is listed.
    """
    write_files(folded_path / folder, {"a.md": "a", database: b""})

    typed = folded_path / folder.lower()
    found = list_entries(resolve_location(typed), typed / database.lower())

    assert found.files == [folded_path / folder / "a.md"]


@pytest.mark.parametrize(
    ("old", "new", "entries"),
    [
        pytest.param("Docs", "docs", ["a.md", "b/c.md", "b/d.md"], id="folder"),
        pytest.param("X/Docs", "X/docs", ["a.md", "b.md"], id="folder-in-a-folder"),
    ],
)
def test_the_files_of_a_folder_renamed_in_letter_case_are_leased_once(
    folded_path: Path, monkeypatch: pytest.MonkeyPatch, old: str, new: str, entries: list[str]
) -> None:
    """
    Arrange: a surveyed folder with files, renamed in letter case only and surveyed again.
    Act: lease every range, then find the paths that are another path's file.
    Assert: each file is leased once under its new path, the old paths are found, and each folder is listed once.
    """
    database, location = survey_files(folded_path, {f"{old}/{entry}": entry for entry in entries})
    (location / old).rename(location / new)
    survey_location(database, str(location))
    listed = Counter[str]()
    list_names = os.listdir

    def count_listing(folder: Path) -> list[str]:
        listed[str(folder)] += 1
        return list_names(folder)

    leased = [each.path for each in lease_every_range(database)]
    monkeypatch.setattr(os, "listdir", count_listing)
    shadowed = list_shadowed([location / name / entry for name in (old, new) for entry in entries])

    assert sorted(leased) == [str(location / new / entry) for entry in entries]
    assert shadowed == {location / old / entry for entry in entries}
    assert set(listed.values()) == {1}


@pytest.mark.parametrize(("held", "real", "text"), [("README", "readme", "alpha\n")])
@pytest.mark.parametrize("directive", ["text=alpha"])
def test_a_file_that_git_names_in_other_letters_is_read(
    folded_path: Path, held: str, real: str, text: str, directive: str
) -> None:
    """
    Arrange: a repository on a disk that ignores letter case. Its index holds a file in other letters than the disk.
    Act: survey it, lease the range, mark it and ask for the status.
    Assert: the file has the path that git gives, and no call says that it is missing.
    """
    database, location = create_location(folded_path, {held: text})
    commit_index(location, [held], ignores_case=True)
    (location / held).rename(location / real)

    surveyed = survey_location(database, str(location))
    leased = lease_next_range(database)
    marked = run_tool(database, mark, leased.range, [directive]).result
    counts = run_tool(database, count_ranges)

    assert surveyed.result == [Row(entry=held)]
    assert (leased.path, len(marked)) == (str(location / held), 1)
    assert (counts.held, counts.files_missing) == (1, 0)


@pytest.mark.parametrize(("first", "second"), [("README", "readme"), ("readme", "README")])
def test_two_names_in_the_index_for_one_file_are_listed_once(folded_path: Path, first: str, second: str) -> None:
    """
    Arrange: an index with two names that differ in letter case, and a disk that keeps the file of the second one.
    Act: survey the repository.
    Assert: only the name on the disk is listed.
    """
    database, location = create_location(folded_path, {first: "text"})
    commit_index(location, [first], ignores_case=False)
    (location / first).rename(location / second)
    run_git(location, "add", second)

    assert survey_location(database, str(location)).result == [Row(entry=second)]


@pytest.mark.parametrize(("names", "unlisted", "text"), [(("README", "readme"), "Readme", "alpha\n")])
def test_two_stored_names_of_a_file_with_a_third_name_are_read_once(
    folded_path: Path, names: tuple[str, str], unlisted: str, text: str
) -> None:
    """
    Arrange: a file surveyed under two names, then renamed to a third one in letter case only.
    Act: ask for the status, then lease every range.
    Assert: one stored name counts as missing, and the text is leased once, under the last stored name.
    """
    first, second = names
    database, location = survey_files(folded_path, {first: text})
    (location / first).rename(location / second)
    survey_location(database, str(location))
    (location / second).rename(location / unlisted)

    counts = run_tool(database, count_ranges)

    assert (counts.not_leased, counts.files_missing) == (1, 1)
    assert [each.path for each in lease_every_range(database)] == [str(location / second)]


@pytest.mark.parametrize(("old", "new", "text", "directive"), [("README", "readme", "alpha\n", "text=alpha")])
def test_a_range_held_during_a_rename_in_letter_case_takes_its_marks(
    folded_path: Path, old: str, new: str, text: str, directive: str
) -> None:
    """
    Arrange: a leased range on a disk that ignores letter case.
    Act: rename the file in letter case only, survey again, and mark the range.
    Assert: the mark is stored, because the path still opens the same text.
    """
    database, location = survey_files(folded_path, {old: text})
    leased = lease_next_range(database)
    (location / old).rename(location / new)
    survey_location(database, str(location))

    assert len(run_tool(database, mark, leased.range, [directive]).result) == 1


@pytest.mark.parametrize(("name", "other", "content"), [("README", "readme", b"\x00\xff")])
def test_a_renamed_file_that_is_not_text_does_not_count_as_missing(
    folded_path: Path, name: str, other: str, content: bytes
) -> None:
    """
    Arrange: a surveyed file that is not text, renamed in letter case only and surveyed again.
    Act: ask for the status.
    Assert: no file counts as missing, as for any other file that is not text.
    """
    database, location = survey_files(folded_path, {name: content})
    (location / name).rename(location / other)
    survey_location(database, str(location))

    assert run_tool(database, count_ranges).files_missing == 0


@pytest.mark.parametrize(("name", "linked"), [("README", "readme")])
def test_two_hard_links_of_a_file_keep_their_paths(tmp_path: Path, name: str, linked: str) -> None:
    """
    Arrange: a file and a hard link to it whose name differs in letter case only.
    Act: find the paths that are another path's file.
    Assert: there are none, because the disk lists both names.
    """
    location = write_files(tmp_path, {name: "text"})
    try:
        (location / linked).hardlink_to(location / name)
    except FileExistsError:
        pytest.skip(f"This disk treats {name} and {linked} as one name")

    assert list_shadowed([location / name, location / linked]) == set()


@pytest.mark.parametrize(("folder", "typed", "mode"), [("Closed", "repo", 0o311)])
def test_a_name_in_a_folder_that_cannot_be_listed_stays_as_typed(
    folded_path: Path, folder: str, typed: str, mode: int
) -> None:
    """
    Arrange: a folder that can be entered but not listed.
    Act: ask for the path on the disk of a name in it.
    Assert: the path is the given one.
    """
    path = write_files(folded_path / folder / typed, {"a.md": "a"})
    path.parent.chmod(mode)
    try:
        assert find_disk_paths([path]) == {path: path}
    finally:
        path.parent.chmod(0o755)


@pytest.mark.parametrize(("folder", "inner"), [("cafe\u0301", "x")])
def test_a_closed_gitignore_above_is_found_when_git_spells_its_folder_in_another_form(
    folded_path: Path, close_path: Close, monkeypatch: pytest.MonkeyPatch, folder: str, inner: str
) -> None:
    """
    Arrange: a repository with a closed .gitignore, and git that gives the composed form of every path, as on a Mac.
    Act: survey a folder in it.
    Assert: the survey is refused with the path of the .gitignore.
    """
    location = write_files(folded_path / folder, {".gitignore": "*.key\n", f"{inner}/a.txt": "a"})
    run_git(location, "init", "-q")
    close_path(location / ".gitignore")
    read_output = git.read_git_output

    def compose(folder: Path, *args: str) -> bytes:
        return unicodedata.normalize("NFC", read_output(folder, *args).decode()).encode()

    monkeypatch.setattr(git, "read_git_output", compose)

    with pytest.raises(ClosedRules) as refused:
        survey_location(folded_path / "atlas.sqlite3", str(location / inner))

    assert refused.value.wrong == ClosedRules([location / ".gitignore"]).wrong
