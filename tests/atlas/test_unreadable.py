from collections.abc import Callable
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.chunks import FileUnreadable
from agent_skills_mcp.atlas.counting import Counts
from agent_skills_mcp.atlas.leasing import NothingLeft
from agent_skills_mcp.atlas.mcp import commit_range, count_ranges, lease_range, list_inventory, mark_range
from agent_skills_mcp.atlas.refusals import list_problems

from .tools import run_tool

type Block = Callable[[Path, pytest.MonkeyPatch], None]


def block_read(file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    read_bytes = Path.read_bytes

    def refuse(path: Path) -> bytes:
        if path == file:
            raise PermissionError(path)
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", refuse)


def block_check(file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lstat = Path.lstat

    def refuse(path: Path) -> object:
        if path == file:
            raise PermissionError(path)
        return lstat(path)

    monkeypatch.setattr(Path, "lstat", refuse)


def loop_folder(file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file.unlink()
    file.parent.rmdir()
    file.parent.symlink_to(file.parent.name)


def survey_files(folder: Path, names: list[str], text: str) -> tuple[Path, Path]:
    database, location = folder / "atlas.sqlite3", folder / "repo"
    for name in names:
        (location / name).parent.mkdir(parents=True, exist_ok=True)
        (location / name).write_text(text, encoding="utf-8")
    run_tool(database, list_inventory, str(location))
    return database, location


def build_counts(not_leased: int, unreadable: int) -> Counts:
    return Counts(
        not_leased=not_leased,
        held=0,
        waiting_for_resolve=0,
        done=0,
        files_changed=0,
        files_missing=0,
        files_unreadable=unreadable,
    )


@pytest.mark.parametrize("block", [block_read, block_check, loop_folder])
@pytest.mark.parametrize(("names", "blocked", "text"), [(["a/f.txt", "b/g.txt"], "a/f.txt", "see ledger\n")])
def test_status_counts_an_unreadable_file_and_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, block: Block, names: list[str], blocked: str, text: str
) -> None:
    """
    Arrange: two surveyed files, one of which cannot be read any more.
    Act: count the ranges.
    Assert: the unreadable file and the range of the other file each count once.
    """
    database, location = survey_files(tmp_path, names, text)
    block(location / blocked, monkeypatch)

    result = run_tool(database, count_ranges)

    assert result == build_counts(1, 1)


@pytest.mark.parametrize("block", [block_read, block_check, loop_folder])
@pytest.mark.parametrize(("names", "blocked", "text"), [(["a/f.txt", "b/g.txt"], "a/f.txt", "see ledger\n")])
def test_an_unreadable_file_is_passed_over_by_a_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, block: Block, names: list[str], blocked: str, text: str
) -> None:
    """
    Arrange: two surveyed files, one of which cannot be read any more.
    Act: lease a range.
    Assert: the lease is on the other file.
    """
    database, location = survey_files(tmp_path, names, text)
    block(location / blocked, monkeypatch)

    result = run_tool(database, lease_range)

    assert result.path == str(location / names[1])


@pytest.mark.parametrize("block", [block_read, block_check, loop_folder])
@pytest.mark.parametrize(("names", "blocked", "text"), [(["a/f.txt", "b/g.txt"], "a/f.txt", "see ledger\n")])
def test_only_an_unreadable_file_left_is_nothing_to_lease(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, block: Block, names: list[str], blocked: str, text: str
) -> None:
    """
    Arrange: two surveyed files, one leased and the other one unreadable.
    Act: lease a range.
    Assert: nothing is left to lease.
    """
    database, location = survey_files(tmp_path, names, text)
    block(location / blocked, monkeypatch)
    run_tool(database, lease_range)

    with pytest.raises(NothingLeft):
        run_tool(database, lease_range)


def parametrize_blocked_files() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(("name", "text", "directive"), [("a/f.txt", "see ledger\n", "text=ledger")])


@pytest.mark.parametrize("block", [block_read, block_check, loop_folder])
@parametrize_blocked_files()
@pytest.mark.parametrize("said", ["is there, but this server cannot read it"])
def test_a_mark_in_an_unreadable_file_is_refused_with_its_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, block: Block, name: str, text: str, directive: str, said: str
) -> None:
    """
    Arrange: a leased range whose file cannot be read any more.
    Act: mark a name in the range.
    Assert: the call is refused with a line that names the file.
    """
    database, location = survey_files(tmp_path, [name], text)
    leased = run_tool(database, lease_range).range

    with monkeypatch.context() as patched:
        block(location / name, patched)
        with pytest.raises(FileUnreadable) as refused:
            run_tool(database, mark_range, leased, [directive])

    [problem] = list_problems(refused.value, {"range": leased}, {})
    assert problem.wrong == f"{location / name} {said}"


@pytest.mark.parametrize("block", [block_read, block_check, loop_folder])
@parametrize_blocked_files()
def test_a_refused_mark_works_after_the_file_can_be_read_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, block: Block, name: str, text: str, directive: str
) -> None:
    """
    Arrange: a leased range, a mark in it that was refused because the file could not be read, and the file readable
    again.
    Act: mark the same name under the same lease.
    Assert: the mark is stored, and the range can be committed.
    """
    database, location = survey_files(tmp_path, [name], text)
    leased = run_tool(database, lease_range).range
    with monkeypatch.context() as patched:
        block(location / name, patched)
        with pytest.raises(FileUnreadable):
            run_tool(database, mark_range, leased, [directive])
    if (location / name).parent.is_symlink():
        (location / name).parent.unlink()
        (location / name).parent.mkdir()
        (location / name).write_text(text, encoding="utf-8")

    result = run_tool(database, mark_range, leased, [directive])

    assert [each.quotes for each in result] == [[directive.removeprefix("text=")]]
    assert run_tool(database, commit_range, leased).range == leased


@pytest.mark.parametrize("error", [FileNotFoundError, NotADirectoryError])
@pytest.mark.parametrize(("name", "text"), [("a/f.txt", "see ledger\n")])
def test_file_that_goes_before_it_is_read_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[OSError], name: str, text: str
) -> None:
    """
    Arrange: a surveyed file that is there when it is checked and gone when it is read.
    Act: count the ranges.
    Assert: the file counts as missing and not as unreadable.
    """
    database, _ = survey_files(tmp_path, [name], text)

    def lose(path: Path) -> bytes:
        raise error(path)

    monkeypatch.setattr(Path, "read_bytes", lose)

    result = run_tool(database, count_ranges)

    assert (result.files_missing, result.files_unreadable) == (1, 0)
