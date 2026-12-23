import asyncio
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import JsonValue

from agent_skills_mcp.atlas.inventory import Reason
from agent_skills_mcp.atlas.listing import ClosedRules
from agent_skills_mcp.atlas.tagging import Checked, NotSurveyed, Tag
from tests.replies import join_text

from .reads import read_inventory
from .test_old_database import get_old_contents, restore_old_database
from .tools import build_environment_server, build_tools

type Close = Callable[[Path], Callable[[], None]]


def write_files(folder: Path, contents: dict[str, str]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in contents.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    return folder


def run_git(folder: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)


def make_folder(folder: Path, _names: list[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)


def make_repository(folder: Path, _names: list[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    run_git(folder, "init", "-q")


def make_tracked_repository(folder: Path, names: list[str]) -> None:
    make_repository(folder, names)
    run_git(folder, "add", "-f", *names)


def build_checked(missing: list[str], unopened: list[str], extra: list[str]) -> Checked:
    return Checked(done=not missing, missing=missing, extra=extra, repeated=[], unopened=unopened)


def tag_entries(database: Path, location: Path, entries: list[str]) -> Checked:
    return build_tools(database).tag_inventory(
        str(location), [Tag(entry=entry, reason=Reason.SOURCE) for entry in entries]
    )


@pytest.mark.parametrize("make", [make_folder, make_repository, make_tracked_repository])
@pytest.mark.parametrize(
    ("contents", "closed", "listed", "unopened"),
    [
        pytest.param({"a.txt": "a", "x/b.txt": "b"}, "x", ["a.txt"], ["x"], id="folder"),
        pytest.param({"a.txt": "a", "x/y/b.txt": "b", "x/c.txt": "c"}, "x/y", ["a.txt", "x/c.txt"], ["x/y"], id="deep"),
        pytest.param({"a.txt": "a", "x/b.txt": "b"}, "x/b.txt", ["a.txt"], ["x/b.txt"], id="file"),
        pytest.param(
            {"a.txt": "a", "x/.gitignore": "*.key\n", "x/b.key": "b", "x/y/c.txt": "c"},
            "x/.gitignore",
            ["a.txt"],
            ["x", "x/.gitignore"],
            id="rules-below",
        ),
    ],
)
def test_a_survey_lists_what_it_can_read_and_names_the_rest(
    user_path: Path,
    close_path: Close,
    make: Callable[[Path, list[str]], None],
    contents: dict[str, str],
    closed: str,
    listed: list[str],
    unopened: list[str],
) -> None:
    """
    Arrange: a location with one closed path, outside git, untracked in a repository, or tracked.
    Act: survey the location.
    Assert: the readable files are listed, and the closed path is named.
    """
    location = write_files(user_path / "repo", contents)
    make(location, list(contents))
    close_path(location / closed)

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(location))

    assert ([each.entry for each in result.result], result.unopened) == (listed, unopened)


@pytest.mark.parametrize("make", [make_folder, make_repository])
@pytest.mark.parametrize(("contents", "closed"), [({"a.txt": "a"}, "empty")])
def test_an_empty_closed_folder_is_named(
    user_path: Path,
    close_path: Close,
    make: Callable[[Path, list[str]], None],
    contents: dict[str, str],
    closed: str,
) -> None:
    """
    Arrange: a location with a closed folder that holds nothing.
    Act: survey the location.
    Assert: the folder is named, because nobody can see that it is empty.
    """
    location = write_files(user_path / "repo", contents)
    make(location, list(contents))
    (location / closed).mkdir()
    close_path(location / closed)

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(location))

    assert ([each.entry for each in result.result], result.unopened) == (list(contents), [closed])


@pytest.mark.parametrize("make", [make_folder, make_repository])
@pytest.mark.parametrize(
    ("contents", "closed"),
    [
        pytest.param({".gitignore": "x/\n", "x/b.txt": "b"}, "x", id="ignored"),
        pytest.param({".gitignore": "x/\n", "x/y/b.txt": "b"}, "x/y", id="below-an-ignored-folder"),
        pytest.param(
            {".gitignore": "x/\n", "x/.gitignore": "*.key\n"}, "x/.gitignore", id="rules-in-an-ignored-folder"
        ),
    ],
)
def test_a_closed_path_that_git_ignores_is_not_named(
    user_path: Path,
    close_path: Close,
    make: Callable[[Path, list[str]], None],
    contents: dict[str, str],
    closed: str,
) -> None:
    """
    Arrange: a location with a closed path that its .gitignore ignores.
    Act: survey the location.
    Assert: only the .gitignore is listed, and nothing is named.
    """
    location = write_files(user_path / "repo", contents)
    make(location, list(contents))
    close_path(location / closed)

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(location))

    assert ([each.entry for each in result.result], result.unopened) == ([".gitignore"], [])


@pytest.mark.parametrize(
    ("contents", "tracked", "closed", "listed"),
    [({".gitignore": "x/\n", "x/a.txt": "a", "x/y/b.txt": "b"}, "x/a.txt", "x/y", [".gitignore", "x/a.txt"])],
)
def test_a_tracked_file_in_an_ignored_folder_names_nothing_beside_it(
    user_path: Path, close_path: Close, contents: dict[str, str], tracked: str, closed: str, listed: list[str]
) -> None:
    """
    Arrange: a repository with a tracked file in an ignored folder, and a closed folder next to that file.
    Act: survey the repository.
    Assert: the tracked file is listed, and the closed folder is not named.
    """
    location = write_files(user_path / "repo", contents)
    make_tracked_repository(location, [tracked])
    close_path(location / closed)

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(location))

    assert ([each.entry for each in result.result], result.unopened) == (listed, [])


@pytest.mark.parametrize("make", [make_folder, make_repository])
@pytest.mark.parametrize(("contents", "inner", "closed"), [({"a.txt": "a", "sub/x/b.txt": "b"}, "sub", "sub/x")])
def test_a_closed_folder_of_another_repository_is_not_named(
    user_path: Path,
    close_path: Close,
    make: Callable[[Path, list[str]], None],
    contents: dict[str, str],
    inner: str,
    closed: str,
) -> None:
    """
    Arrange: a location that holds another repository, with a closed folder in that one.
    Act: survey the location.
    Assert: the other repository is left out, and nothing is named.
    """
    location = write_files(user_path / "repo", contents)
    make(location, [])
    make_repository(location / inner, [])
    close_path(location / closed)

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(location))

    assert ([each.entry for each in result.result], result.unopened) == (["a.txt"], [])


@pytest.mark.parametrize(("name", "contents", "closed"), [("f", {"f/a.txt": "a", "f/x/b.txt": "b"}, "f/x")])
def test_a_tracked_file_that_became_a_folder_names_the_closed_folder_in_it(
    user_path: Path, close_path: Close, name: str, contents: dict[str, str], closed: str
) -> None:
    """
    Arrange: a repository that tracks a file, which is now a folder with a closed folder in it.
    Act: survey the repository.
    Assert: the readable file is listed, and the closed folder is named.
    """
    location = write_files(user_path / "repo", {name: name})
    make_tracked_repository(location, [name])
    (location / name).unlink()
    write_files(location, contents)
    close_path(location / closed)

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(location))

    assert ([each.entry for each in result.result], result.unopened) == (["f/a.txt"], [closed])


@pytest.mark.parametrize("inner", ["x", "x/y", "x/y/z"])
@pytest.mark.parametrize("contents", [{".gitignore": "x/\n", "x/y/z/a.txt": "a"}])
def test_a_location_in_an_ignored_folder_holds_nothing(user_path: Path, contents: dict[str, str], inner: str) -> None:
    """
    Arrange: a repository, and a location one, two or three levels inside a folder that it ignores.
    Act: survey the location.
    Assert: the survey answers that nothing is listed and nothing is named, because git ignores the location.
    """
    location = write_files(user_path / "repo", contents)
    make_repository(location, [])

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(location / inner))

    assert (result.result, result.unopened) == ([], [])


@pytest.mark.parametrize("inner", [".", "x"])
@pytest.mark.parametrize("contents", [{".gitignore": "*.key\n", "x/a.txt": "a", "x/b.key": "b"}])
def test_closed_rules_at_the_location_or_above_it_refuse_the_survey(
    user_path: Path, close_path: Close, contents: dict[str, str], inner: str
) -> None:
    """
    Arrange: a repository whose top .gitignore is closed.
    Act: survey the repository, or a folder in it.
    Assert: the survey is refused with the path of the .gitignore, and no database is made.
    """
    location = write_files(user_path / "repo", contents)
    make_repository(location, [])
    close_path(location / ".gitignore")
    database = user_path / "atlas.sqlite3"

    with pytest.raises(ClosedRules) as refused:
        build_tools(database).list_inventory(str(location / inner))

    assert refused.value.paths == [location / ".gitignore"]
    assert not database.exists()


def write_rules_folder(rules: Path) -> None:
    rules.mkdir()


def write_rules_link(rules: Path) -> None:
    rules.symlink_to("a.txt")


def write_dead_rules_link(rules: Path) -> None:
    rules.symlink_to("gone")


@pytest.mark.parametrize("make", [make_folder, make_repository])
@pytest.mark.parametrize(
    ("write", "listed"),
    [
        (write_rules_folder, ["a.txt", "x/a.txt"]),
        (write_rules_link, ["a.txt", "x/.gitignore", "x/a.txt"]),
        (write_dead_rules_link, ["a.txt", "x/.gitignore", "x/a.txt"]),
    ],
)
@pytest.mark.parametrize("contents", [{"a.txt": "a", "x/a.txt": "a"}])
def test_rules_that_are_not_a_file_close_nothing(
    user_path: Path,
    make: Callable[[Path, list[str]], None],
    write: Callable[[Path], None],
    listed: list[str],
    contents: dict[str, str],
) -> None:
    """
    Arrange: a folder with a .gitignore that is a folder, a symlink or a symlink to nothing.
    Act: survey the location.
    Assert: the files next to it are listed, and nothing is named.
    """
    location = write_files(user_path / "repo", contents)
    make(location, [])
    write(location / "x" / ".gitignore")

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(location))

    assert ([each.entry for each in result.result], result.unopened) == (listed, [])


def survey_new_files(folder: Path) -> tuple[Path, Path, str]:
    database, location = folder / "atlas.sqlite3", write_files(folder / "repo", {"a.sql": "a", "b.sql": "b"})
    build_tools(database).list_inventory(str(location))
    return database, location, "b.sql"


def restore_older_files(folder: Path) -> tuple[Path, Path, str]:
    database, location = restore_old_database(folder, get_old_contents())
    return database, location, "b.sql"


@pytest.mark.parametrize("prepare", [survey_new_files, restore_older_files])
@pytest.mark.parametrize("new", ["new.txt"])
def test_a_known_file_that_is_closed_keeps_its_entry_and_a_new_one_gets_none(
    user_path: Path, close_path: Close, prepare: Callable[[Path], tuple[Path, Path, str]], new: str
) -> None:
    """
    Arrange: a surveyed location, one of whose files is closed, with a new file that is closed too.
    Act: survey the location again.
    Assert: both files are named and not listed. The inventory still has the known file and does not have the new one.
    """
    database, location, known = prepare(user_path)
    before = read_inventory(database, location)
    write_files(location, {new: new})
    close_path(location / known)
    close_path(location / new)

    result = build_tools(database).list_inventory(str(location))

    assert result.unopened == [known, new]
    assert not {known, new} & {each.entry for each in result.result}
    assert read_inventory(database, location) == before


@pytest.mark.parametrize("prepare", [survey_new_files, restore_older_files])
def test_a_file_that_is_opened_again_is_asked_for(
    user_path: Path, close_path: Close, prepare: Callable[[Path], tuple[Path, Path, str]]
) -> None:
    """
    Arrange: a survey that named a closed file, and the file opened after it.
    Act: survey the location again.
    Assert: nothing is named any more, and inventory_tag names nothing.
    """
    database, location, known = prepare(user_path)
    write_files(location, {known: "other text"})
    open_again = close_path(location / known)
    named = build_tools(database).list_inventory(str(location)).unopened
    open_again()

    result = build_tools(database).list_inventory(str(location))

    assert named == [known]
    assert result.unopened == []
    assert tag_entries(database, location, []).unopened == []


@pytest.mark.parametrize(("contents", "closed"), [({"a.txt": "a", "x/b.txt": "b"}, "x")])
def test_inventory_tag_is_done_and_still_names_the_closed_path(
    user_path: Path, close_path: Close, contents: dict[str, str], closed: str
) -> None:
    """
    Arrange: a survey that named a closed folder.
    Act: give every listed entry its reason.
    Assert: the reply says done and names the folder.
    """
    location = write_files(user_path / "repo", contents)
    close_path(location / closed)
    database = user_path / "atlas.sqlite3"
    listed = [each.entry for each in build_tools(database).list_inventory(str(location)).result]

    result = tag_entries(database, location, listed)

    assert result == build_checked([], [closed], [])


@pytest.mark.parametrize(("contents", "closed"), [({"a.txt": "a", "x/b.txt": "b"}, "x")])
def test_a_finished_inventory_still_names_the_closed_path(
    user_path: Path, close_path: Close, contents: dict[str, str], closed: str
) -> None:
    """
    Arrange: a survey that named a closed folder, with every listed entry tagged.
    Act: send no tag.
    Assert: the reply says done and names the folder.
    """
    location = write_files(user_path / "repo", contents)
    close_path(location / closed)
    database = user_path / "atlas.sqlite3"
    listed = [each.entry for each in build_tools(database).list_inventory(str(location)).result]
    tag_entries(database, location, listed)

    result = tag_entries(database, location, [])

    assert result == build_checked([], [closed], [])


@pytest.mark.parametrize(("name", "text"), [("a.txt", "a")])
def test_a_new_closed_file_as_the_whole_location_is_named(
    user_path: Path, close_path: Close, name: str, text: str
) -> None:
    """
    Arrange: a survey of a new file that is closed.
    Act: tag it.
    Assert: the survey listed nothing and named the file. The reply says done, names it, and has the tag as extra.
    """
    location = write_files(user_path / "repo", {name: text}) / name
    close_path(location)
    database = user_path / "atlas.sqlite3"
    surveyed = build_tools(database).list_inventory(str(location))

    result = tag_entries(database, location, ["."])

    assert (surveyed.result, surveyed.unopened) == ([], ["."])
    assert result == build_checked([], ["."], ["."])


@pytest.mark.parametrize("contents", [{"a.txt": "a"}])
def test_a_location_without_a_survey_is_still_refused(user_path: Path, contents: dict[str, str]) -> None:
    """
    Arrange: a location that no survey has listed.
    Act: tag it.
    Assert: the call is refused.
    """
    location = write_files(user_path / "repo", contents)

    with pytest.raises(NotSurveyed):
        tag_entries(user_path / "atlas.sqlite3", location, [])


@pytest.mark.parametrize(("contents", "closed"), [({"a.txt": "a", "x/b.txt": "b"}, "x")])
def test_a_survey_of_the_folder_itself_leaves_it_named_above(
    user_path: Path, close_path: Close, contents: dict[str, str], closed: str
) -> None:
    """
    Arrange: a survey that named a closed folder, and the folder opened after it.
    Act: survey that folder on its own.
    Assert: the location above still names the folder.
    """
    location = write_files(user_path / "repo", contents)
    open_again = close_path(location / closed)
    database = user_path / "atlas.sqlite3"
    build_tools(database).list_inventory(str(location))
    open_again()

    build_tools(database).list_inventory(str(location / closed))

    assert tag_entries(database, location, []).unopened == [closed]


@pytest.mark.parametrize(("contents", "closed"), [({"a.txt": "a", "x/b.txt": "b"}, "x")])
def test_the_next_survey_of_the_location_clears_its_paths(
    user_path: Path, close_path: Close, contents: dict[str, str], closed: str
) -> None:
    """
    Arrange: a survey that named a closed folder, and the folder opened after it.
    Act: survey the location again.
    Assert: inventory_tag names nothing.
    """
    location = write_files(user_path / "repo", contents)
    open_again = close_path(location / closed)
    database = user_path / "atlas.sqlite3"
    build_tools(database).list_inventory(str(location))
    open_again()

    build_tools(database).list_inventory(str(location))

    assert tag_entries(database, location, []).unopened == []


@pytest.mark.parametrize(
    ("closed", "expected"),
    [
        pytest.param(["x"], {"result": [], "unopened": ["x"]}, id="closed"),
        pytest.param(list[str](), {"result": [{"entry": "x/b.txt"}]}, id="open"),
    ],
)
@pytest.mark.parametrize("contents", [{"x/b.txt": "b"}])
def test_the_reply_keeps_result_and_leaves_out_an_empty_unopened(
    user_path: Path,
    close_path: Close,
    monkeypatch: pytest.MonkeyPatch,
    contents: dict[str, str],
    closed: list[str],
    expected: JsonValue,
) -> None:
    """
    Arrange: a location whose one folder is closed or open.
    Act: call inventory_list on the server.
    Assert: the reply has result, also when it is empty, and unopened only when a path is named.
    """
    location = write_files(user_path / "repo", contents)
    for name in closed:
        close_path(location / name)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(user_path / "atlas.sqlite3"))

    async def call_tool() -> JsonValue:
        async with Client(build_environment_server()) as client:
            return (await client.call_tool("inventory_list", {"location": str(location)})).structured_content

    assert asyncio.run(call_tool()) == expected


@pytest.mark.parametrize("contents", [{".gitignore": "*.key\n", "a.txt": "a"}])
def test_closed_rules_are_refused_in_plain_words(
    user_path: Path, close_path: Close, monkeypatch: pytest.MonkeyPatch, contents: dict[str, str]
) -> None:
    """
    Arrange: a location whose .gitignore is closed.
    Act: call inventory_list on the server.
    Assert: the reply is a refusal of the location that names the .gitignore.
    """
    location = write_files(user_path / "repo", contents)
    close_path(location / ".gitignore")
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(user_path / "atlas.sqlite3"))

    async def call_tool() -> tuple[bool, str]:
        async with Client(build_environment_server()) as client:
            result = await client.call_tool("inventory_list", {"location": str(location)}, raise_on_error=False)
            return result.is_error, join_text(result.content)

    failed, said = asyncio.run(call_tool())

    assert failed
    assert "- location is" in said
    assert f"cannot open {location / '.gitignore'}" in said


@pytest.mark.parametrize("closed", ["x", "x/b.txt"])
@pytest.mark.parametrize("contents", [{"a.txt": "alpha\n", "x/b.txt": "beta\n"}])
def test_status_and_a_lease_pass_over_a_closed_path(
    user_path: Path, close_path: Close, contents: dict[str, str], closed: str
) -> None:
    """
    Arrange: a surveyed location with two files, one of which is closed after the survey.
    Act: lease a range.
    Assert: the lease is on the open file, and status counts one unreadable file.
    """
    location = write_files(user_path / "repo", contents)
    database = user_path / "atlas.sqlite3"
    build_tools(database).list_inventory(str(location))
    close_path(location / closed)

    leased = build_tools(database).lease_range()

    assert leased.path == str(location / "a.txt")
    assert build_tools(database).count_ranges().files_unreadable == 1


@pytest.mark.parametrize("closed", [".git", ".git/HEAD", ".git/objects", ".git/refs", ".git/info", ".git/info/exclude"])
@pytest.mark.parametrize("inner", [".", "x", "x/y"])
@pytest.mark.parametrize("contents", [{".gitignore": "*.key\n", "x/a.txt": "a", "x/y/s.key": "s"}])
def test_a_closed_repository_at_the_location_or_above_it_refuses_the_survey(
    user_path: Path, close_path: Close, contents: dict[str, str], inner: str, closed: str
) -> None:
    """
    Arrange: a repository that ignores a key, with its .git closed or a part of it that git needs.
    Act: survey the repository, or a folder in it.
    Assert: the survey is refused with the path of the .git, and no database is made.
    """
    location = write_files(user_path / "repo", contents)
    make_repository(location, [])
    close_path(location / closed)
    database = user_path / "atlas.sqlite3"

    with pytest.raises(ClosedRules) as refused:
        build_tools(database).list_inventory(str(location / inner))

    assert refused.value.paths == [location / ".git"]
    assert not database.exists()


@pytest.mark.parametrize("closed", [".git", ".git/objects", ".git/refs"])
@pytest.mark.parametrize("contents", [{".gitignore": "*.key\n", "x/s.key": "s"}])
def test_a_worktree_of_a_closed_repository_refuses_the_survey(
    user_path: Path, close_path: Close, contents: dict[str, str], closed: str
) -> None:
    """
    Arrange: a worktree with a key that it ignores, and the .git of its repository closed, or a part of it.
    Act: survey a folder of the worktree.
    Assert: the survey is refused with the path of the worktree's .git.
    """
    location, worktree = user_path / "repo", user_path / "linked"
    make_repository(location, [])
    run_git(location, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "first")
    run_git(location, "worktree", "add", "-q", str(worktree))
    write_files(worktree, contents)
    close_path(location / closed)

    with pytest.raises(ClosedRules) as refused:
        build_tools(user_path / "atlas.sqlite3").list_inventory(str(worktree / "x"))

    assert refused.value.paths == [worktree / ".git"]


@pytest.mark.parametrize("make", [make_folder, make_repository])
@pytest.mark.parametrize(("contents", "inner"), [({"a.txt": "a", "sub/b.txt": "b"}, "sub")])
def test_a_closed_repository_below_the_location_is_named(
    user_path: Path,
    close_path: Close,
    make: Callable[[Path, list[str]], None],
    contents: dict[str, str],
    inner: str,
) -> None:
    """
    Arrange: a location that holds another repository, whose .git is closed.
    Act: survey the location.
    Assert: the files of the other repository are left out, and its folder and its .git are named.
    """
    location = write_files(user_path / "repo", contents)
    make(location, [])
    make_repository(location / inner, [])
    close_path(location / inner / ".git")

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(location))

    assert ([each.entry for each in result.result], result.unopened) == (["a.txt"], [inner, f"{inner}/.git"])


@pytest.mark.parametrize("contents", [{"repo/a.txt": "a"}])
def test_an_open_repository_inside_a_closed_one_is_surveyed(
    user_path: Path, close_path: Close, contents: dict[str, str]
) -> None:
    """
    Arrange: a repository inside another one, whose .git is closed.
    Act: survey the inner repository.
    Assert: its file is listed, because the outer repository has no say in it.
    """
    outer = write_files(user_path / "outer", contents)
    make_repository(outer, [])
    make_repository(outer / "repo", [])
    close_path(outer / ".git")

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(outer / "repo"))

    assert ([each.entry for each in result.result], result.unopened) == (["a.txt"], [])


@pytest.mark.parametrize("mode", [0o400, 0o100])
@pytest.mark.parametrize("make", [make_folder, make_repository, make_tracked_repository])
@pytest.mark.parametrize(("contents", "closed"), [({"a.txt": "a", "x/b.txt": "b", "x/y/c.txt": "c"}, "x")])
def test_a_half_closed_folder_is_named_alone(
    user_path: Path,
    close_path: Close,
    make: Callable[[Path, list[str]], None],
    contents: dict[str, str],
    closed: str,
    mode: int,
) -> None:
    """
    Arrange: a folder with only read permission or only enter permission, and another folder in it.
    Act: survey the location.
    Assert: the folder is named, and no path below it is.
    """
    location = write_files(user_path / "repo", contents)
    make(location, list(contents))
    close_path(location / closed)
    (location / closed).chmod(mode)

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(location))

    assert ([each.entry for each in result.result], result.unopened) == (["a.txt"], [closed])


@pytest.mark.parametrize("contents", [{"sub/a.txt": "a"}])
def test_a_closed_repository_inside_an_open_one_refuses_its_own_survey(
    user_path: Path, close_path: Close, contents: dict[str, str]
) -> None:
    """
    Arrange: an open repository, and a repository inside it whose .git is closed.
    Act: survey the inner repository.
    Assert: the survey is refused with the path of the inner .git.
    """
    outer = write_files(user_path / "outer", contents)
    make_repository(outer, [])
    make_repository(outer / "sub", [])
    close_path(outer / "sub" / ".git")

    with pytest.raises(ClosedRules) as refused:
        build_tools(user_path / "atlas.sqlite3").list_inventory(str(outer / "sub"))

    assert refused.value.paths == [outer / "sub" / ".git"]


def write_empty_marker(marker: Path) -> None:
    marker.mkdir()


def write_looped_marker(marker: Path) -> None:
    marker.symlink_to(marker)


def write_lost_repository(marker: Path) -> None:
    marker.mkdir()
    (marker / "commondir").write_text("x" * 5000)


@pytest.mark.parametrize("inner", [".", "x"])
@pytest.mark.parametrize("write", [write_empty_marker, write_looped_marker, write_lost_repository])
@pytest.mark.parametrize("contents", [{"x/a.txt": "a"}])
def test_a_marker_that_is_no_repository_is_not_closed(
    user_path: Path, write: Callable[[Path], None], contents: dict[str, str], inner: str
) -> None:
    """
    Arrange: a location that has a broken .git, or holds a folder that has one.
    Act: survey the location.
    Assert: its file is listed, and nothing is named.
    """
    location = write_files(user_path / "repo", contents)
    write(location / inner / ".git")

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(location))

    assert ([each.entry for each in result.result], result.unopened) == (list(contents), [])


@pytest.mark.parametrize("inner", [".", "x"])
@pytest.mark.parametrize("contents", [{"x/a.txt": "a"}])
@pytest.mark.parametrize(
    "text",
    [
        pytest.param("a note\n", id="note"),
        pytest.param("a note\n" * 1000, id="long-note"),
        pytest.param("a\0b", id="zero-byte"),
        pytest.param("gitdir: a\0b\n", id="zero-byte-in-path"),
        pytest.param("gitdir: gone\n", id="gone"),
        pytest.param(f"gitdir: {'x' * 5000}\n", id="long-path"),
    ],
)
def test_a_marker_file_that_leads_nowhere_is_not_closed(
    user_path: Path, contents: dict[str, str], text: str, inner: str
) -> None:
    """
    Arrange: a location that has a .git file that leads to no repository, or holds a folder that has one.
    Act: survey the location.
    Assert: its file is listed, and nothing is named.
    """
    location = write_files(user_path / "repo", contents)
    (location / inner / ".git").write_text(text)

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(location))

    assert ([each.entry for each in result.result], result.unopened) == (list(contents), [])


def link_to_repository(marker: Path, store: Path) -> None:
    make_repository(store / "real", [])
    marker.symlink_to(store / "real" / ".git")


def link_to_marker(marker: Path, store: Path) -> None:
    make_repository(store / "real", [])
    store.joinpath("marker").write_text(f"gitdir: {store / 'real' / '.git'}\n")
    marker.symlink_to(store / "marker")


@pytest.mark.parametrize("link", [link_to_repository, link_to_marker])
@pytest.mark.parametrize("contents", [{"x/a.txt": "a"}])
def test_a_link_to_a_closed_repository_refuses_the_survey(
    user_path: Path, close_path: Close, link: Callable[[Path, Path], None], contents: dict[str, str]
) -> None:
    """
    Arrange: a folder whose .git is a symlink into a closed folder.
    Act: survey a folder in it.
    Assert: the survey is refused with the path of the .git.
    """
    location, store = write_files(user_path / "repo", contents), user_path / "store"
    link(location / ".git", store)
    close_path(store)

    with pytest.raises(ClosedRules) as refused:
        build_tools(user_path / "atlas.sqlite3").list_inventory(str(location / "x"))

    assert refused.value.paths == [location / ".git"]


@pytest.mark.parametrize("link", [link_to_repository, link_to_marker])
@pytest.mark.parametrize(("contents", "inner"), [({"a.txt": "a", "x/b.txt": "b"}, "x")])
def test_a_link_to_a_closed_repository_below_the_location_is_named(
    user_path: Path,
    close_path: Close,
    link: Callable[[Path, Path], None],
    contents: dict[str, str],
    inner: str,
) -> None:
    """
    Arrange: a location with a folder whose .git is a symlink into a closed folder.
    Act: survey the location.
    Assert: the files of that folder are left out, and the folder and its .git are named.
    """
    location, store = write_files(user_path / "repo", contents), user_path / "store"
    link(location / inner / ".git", store)
    close_path(store)

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(location))

    assert ([each.entry for each in result.result], result.unopened) == (["a.txt"], [inner, f"{inner}/.git"])


@pytest.mark.parametrize("mode", [0o100])
@pytest.mark.parametrize("contents", [{".gitignore": "*.key\n", "s.key": "s"}])
def test_a_repository_that_git_can_enter_is_not_closed(
    user_path: Path, close_path: Close, contents: dict[str, str], mode: int
) -> None:
    """
    Arrange: a repository whose .git can be entered and not listed.
    Act: survey the repository.
    Assert: the ignored key is left out, and nothing is named.
    """
    location = write_files(user_path / "repo", contents)
    make_repository(location, [])
    close_path(location / ".git")
    (location / ".git").chmod(mode)

    result = build_tools(user_path / "atlas.sqlite3").list_inventory(str(location))

    assert ([each.entry for each in result.result], result.unopened) == ([".gitignore"], [])
