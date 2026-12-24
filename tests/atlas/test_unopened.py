from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import JsonValue

from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.models.inventory import Checked, Reason, Tag
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tools.extraction import count_ranges
from agent_skills_mcp.atlas.tools.inventory import tag_inventory

from .files import run_git, write_files
from .ranges import lease_every_range
from .reads import read_inventory, select_changes
from .tools import build_settings, call_store, call_tool, create_database, run_tool, survey_location

type Close = Callable[[Path], Callable[[], None]]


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


def tag_entries(settings: Settings, location: Path, entries: list[str]) -> Checked:
    return run_tool(
        settings, tag_inventory, str(location), [Tag(entry=entry, reason=Reason.SOURCE) for entry in entries]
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

    result = survey_location(build_settings(user_path / "atlas.sqlite3"), str(location))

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

    result = survey_location(build_settings(user_path / "atlas.sqlite3"), str(location))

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

    result = survey_location(build_settings(user_path / "atlas.sqlite3"), str(location))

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

    result = survey_location(build_settings(user_path / "atlas.sqlite3"), str(location))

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

    result = survey_location(build_settings(user_path / "atlas.sqlite3"), str(location))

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

    result = survey_location(build_settings(user_path / "atlas.sqlite3"), str(location))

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

    result = survey_location(build_settings(user_path / "atlas.sqlite3"), str(location / inner))

    assert (result.result, result.unopened) == ([], [])


@pytest.mark.parametrize("said", ["cannot tell what git ignores"])
@pytest.mark.parametrize("inner", [".", "x"])
@pytest.mark.parametrize("contents", [{".gitignore": "*.key\n", "x/a.txt": "a", "x/b.key": "b"}])
def test_closed_rules_at_the_location_or_above_it_refuse_the_survey(
    user_path: Path, close_path: Close, contents: dict[str, str], inner: str, said: str
) -> None:
    """
    Arrange: a repository whose top .gitignore is closed.
    Act: survey the repository, or a folder in it.
    Assert: the survey is refused with the path of the .gitignore, and nothing is recorded.
    """
    location = write_files(user_path / "repo", contents)
    make_repository(location, [])
    close_path(location / ".gitignore")
    settings = build_settings(user_path / "atlas.sqlite3")

    with pytest.raises(Refusal, match=said) as refused:
        survey_location(settings, str(location / inner))

    assert str(location / ".gitignore") in refused.value.wrong
    assert not call_store(settings.engine, select_changes)


def write_rules_link(rules: Path) -> None:
    rules.symlink_to("a.txt")


def write_dead_rules_link(rules: Path) -> None:
    rules.symlink_to("gone")


@pytest.mark.parametrize("make", [make_folder, make_repository])
@pytest.mark.parametrize(
    ("write", "listed"),
    [
        (Path.mkdir, ["a.txt", "x/a.txt"]),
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

    result = survey_location(build_settings(user_path / "atlas.sqlite3"), str(location))

    assert ([each.entry for each in result.result], result.unopened) == (listed, [])


def survey_new_files(folder: Path) -> tuple[Settings, Path, str]:
    settings, location = (
        build_settings(folder / "atlas.sqlite3"),
        write_files(folder / "repo", {"a.sql": "a", "b.sql": "b"}),
    )
    survey_location(settings, str(location))
    return settings, location, "b.sql"


@pytest.mark.parametrize("new", ["new.txt"])
def test_a_known_file_that_is_closed_keeps_its_entry_and_a_new_one_gets_none(
    user_path: Path, close_path: Close, new: str
) -> None:
    """
    Arrange: a surveyed location, one of whose files is closed, with a new file that is closed too.
    Act: survey the location again.
    Assert: both files are named and not listed. The inventory still has the known file and does not have the new one.
    """
    settings, location, known = survey_new_files(user_path)
    before = read_inventory(settings, location)
    write_files(location, {new: new})
    close_path(location / known)
    close_path(location / new)

    result = survey_location(settings, str(location))

    assert result.unopened == [known, new]
    assert not {known, new} & {each.entry for each in result.result}
    assert read_inventory(settings, location) == before


def test_a_file_that_is_opened_again_is_asked_for(user_path: Path, close_path: Close) -> None:
    """
    Arrange: a survey that named a closed file, and the file opened after it.
    Act: survey the location again.
    Assert: nothing is named any more, and tag_inventory names nothing.
    """
    settings, location, known = survey_new_files(user_path)
    write_files(location, {known: "other text"})
    open_again = close_path(location / known)
    named = survey_location(settings, str(location)).unopened
    open_again()

    result = survey_location(settings, str(location))

    assert named == [known]
    assert result.unopened == []
    assert tag_entries(settings, location, []).unopened == []


@pytest.mark.parametrize(("contents", "closed"), [({"a.txt": "a", "x/b.txt": "b"}, "x")])
def test_tag_inventory_is_done_and_still_names_the_closed_path(
    user_path: Path, close_path: Close, contents: dict[str, str], closed: str
) -> None:
    """
    Arrange: a survey that named a closed folder.
    Act: give every listed entry its reason.
    Assert: the reply says done and names the folder.
    """
    location = write_files(user_path / "repo", contents)
    close_path(location / closed)
    settings = build_settings(user_path / "atlas.sqlite3")
    listed = [each.entry for each in survey_location(settings, str(location)).result]

    result = tag_entries(settings, location, listed)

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
    settings = build_settings(user_path / "atlas.sqlite3")
    listed = [each.entry for each in survey_location(settings, str(location)).result]
    tag_entries(settings, location, listed)

    result = tag_entries(settings, location, [])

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
    settings = build_settings(user_path / "atlas.sqlite3")
    surveyed = survey_location(settings, str(location))

    result = tag_entries(settings, location, ["."])

    assert (surveyed.result, surveyed.unopened) == ([], ["."])
    assert result == build_checked([], ["."], ["."])


@pytest.mark.parametrize("said", ["has not been surveyed"])
@pytest.mark.parametrize("contents", [{"a.txt": "a"}])
def test_a_location_without_a_survey_is_still_refused(user_path: Path, contents: dict[str, str], said: str) -> None:
    """
    Arrange: a location that no survey has listed.
    Act: tag it.
    Assert: the call is refused.
    """
    location = write_files(user_path / "repo", contents)
    create_database(user_path / "atlas.sqlite3")

    with pytest.raises(Refusal, match=said):
        tag_entries(build_settings(user_path / "atlas.sqlite3"), location, [])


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
    settings = build_settings(user_path / "atlas.sqlite3")
    survey_location(settings, str(location))
    open_again()

    survey_location(settings, str(location / closed))

    assert tag_entries(settings, location, []).unopened == [closed]


@pytest.mark.parametrize(("contents", "closed"), [({"a.txt": "a", "x/b.txt": "b"}, "x")])
def test_the_next_survey_of_the_location_clears_its_paths(
    user_path: Path, close_path: Close, contents: dict[str, str], closed: str
) -> None:
    """
    Arrange: a survey that named a closed folder, and the folder opened after it.
    Act: survey the location again.
    Assert: tag_inventory names nothing.
    """
    location = write_files(user_path / "repo", contents)
    open_again = close_path(location / closed)
    settings = build_settings(user_path / "atlas.sqlite3")
    survey_location(settings, str(location))
    open_again()

    survey_location(settings, str(location))

    assert tag_entries(settings, location, []).unopened == []


@pytest.mark.parametrize(
    ("closed", "expected"),
    [
        pytest.param(["x"], {"result": [], "unopened": ["x"]}, id="closed"),
        pytest.param(list[str](), {"result": [{"entry": "x/b.txt"}], "unopened": []}, id="open"),
    ],
)
@pytest.mark.parametrize("contents", [{"x/b.txt": "b"}])
def test_the_reply_has_result_and_unopened_when_they_are_empty(
    user_path: Path,
    close_path: Close,
    contents: dict[str, str],
    closed: list[str],
    expected: JsonValue,
) -> None:
    """
    Arrange: a location whose one folder is closed or open.
    Act: call list_inventory on the server.
    Assert: the reply has result and unopened, also when one of them is empty.
    """
    location = write_files(user_path / "repo", contents)
    for name in closed:
        close_path(location / name)

    failed, reply, _ = call_tool(
        build_settings(user_path / "atlas.sqlite3"), "list_inventory", {"location": str(location)}
    )

    assert not failed
    assert reply == expected


@pytest.mark.parametrize("contents", [{".gitignore": "*.key\n", "a.txt": "a"}])
def test_closed_rules_are_refused_in_plain_words(user_path: Path, close_path: Close, contents: dict[str, str]) -> None:
    """
    Arrange: a location whose .gitignore is closed.
    Act: call list_inventory on the server.
    Assert: the reply is a refusal of the location that names the .gitignore.
    """
    location = write_files(user_path / "repo", contents)
    close_path(location / ".gitignore")

    failed, _, said = call_tool(
        build_settings(user_path / "atlas.sqlite3"), "list_inventory", {"location": str(location)}
    )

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
    Act: lease ranges until none is left.
    Assert: the only lease is on the open file, and status counts one unreadable file.
    """
    location = write_files(user_path / "repo", contents)
    settings = build_settings(user_path / "atlas.sqlite3")
    survey_location(settings, str(location))
    close_path(location / closed)

    leased = lease_every_range(settings)

    assert [each.path for each in leased] == [str(location / "a.txt")]
    assert run_tool(settings, count_ranges).files_unreadable == 1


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

    result = survey_location(build_settings(user_path / "atlas.sqlite3"), str(location))

    assert ([each.entry for each in result.result], result.unopened) == (["a.txt"], [closed])
