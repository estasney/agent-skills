from collections.abc import Callable
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.chunks import FileUnreadable
from agent_skills_mcp.atlas.counting import Counts
from agent_skills_mcp.atlas.leasing import NothingLeft
from agent_skills_mcp.atlas.refusals import list_problems

from .commands import commit, count_ranges, lease_range, mark, survey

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
    survey(database, location)
    return database, location


def build_counts(not_leased: int, held: int, unreadable: int) -> Counts:
    return Counts(
        not_leased=not_leased,
        held=held,
        waiting_for_resolve=0,
        done=0,
        files_changed=0,
        files_missing=0,
        files_unreadable=unreadable,
    )


@pytest.mark.parametrize("block", [block_read, block_check, loop_folder])
@pytest.mark.parametrize(("names", "blocked", "text"), [(["a/f.txt", "b/g.txt"], "a/f.txt", "see ledger\n")])
def test_one_unreadable_file_stops_no_other_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, block: Block, names: list[str], blocked: str, text: str
) -> None:
    """
    Arrange: two surveyed files, one of which cannot be read any more.
    Act: count the ranges, lease one and lease again.
    Assert: status counts the file as unreadable, the lease is on the other file, and then nothing is left.
    """
    database, location = survey_files(tmp_path, names, text)
    block(location / blocked, monkeypatch)

    before = count_ranges(database)
    leased = lease_range(database)

    assert before == build_counts(1, 0, 1)
    assert leased.path == str(location / names[1])
    assert count_ranges(database) == build_counts(0, 1, 1)
    with pytest.raises(NothingLeft):
        lease_range(database)


@pytest.mark.parametrize("block", [block_read, block_check, loop_folder])
@pytest.mark.parametrize(
    ("name", "text", "directive", "said"),
    [("a/f.txt", "see ledger\n", "text=ledger", "is there, but this server cannot read it")],
)
def test_range_of_an_unreadable_file_is_refused_until_it_can_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, block: Block, name: str, text: str, directive: str, said: str
) -> None:
    """
    Arrange: a leased range whose file cannot be read any more.
    Act: mark a name in the range.
    Assert: the call is refused with a line that names the file. The same call works after the file can be read again.
    """
    database, location = survey_files(tmp_path, [name], text)
    leased = lease_range(database).range
    with monkeypatch.context() as patched:
        block(location / name, patched)
        with pytest.raises(FileUnreadable) as refused:
            mark(database, leased, [directive])
        [problem] = list_problems(refused.value, {"range": leased}, {})
    if (location / name).parent.is_symlink():
        (location / name).parent.unlink()
        (location / name).parent.mkdir()
        (location / name).write_text(text, encoding="utf-8")

    result = mark(database, leased, [directive])

    assert problem.wrong == f"{location / name} {said}"
    assert [each.quotes for each in result] == [[directive.removeprefix("text=")]]
    assert commit(database, leased).range == leased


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

    result = count_ranges(database)

    assert (result.files_missing, result.files_unreadable) == (1, 0)
