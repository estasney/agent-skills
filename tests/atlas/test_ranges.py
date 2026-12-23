import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from itertools import permutations
from pathlib import Path
from urllib.parse import quote

import pytest
from fastmcp import Client
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import JsonValue

from agent_skills_mcp.atlas.chunks import FileChanged, FileMissing, LeaseEnded, Stage, UnknownRange
from agent_skills_mcp.atlas.counting import Counts
from agent_skills_mcp.atlas.directives import Refused
from agent_skills_mcp.atlas.leasing import Leased, NothingLeft
from agent_skills_mcp.atlas.marking import MarkClosed
from agent_skills_mcp.atlas.refusals import explain_settings
from agent_skills_mcp.atlas.settings import BadRuntimeSettings, get_variable_name

from .reads import list_items
from .tools import Clock, build_environment_server, build_tools


def write_files(root: Path, contents: dict[str, bytes]) -> Path:
    for name, data in contents.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    return root


def survey_files(tmp_path: Path, contents: dict[str, bytes]) -> tuple[Path, Path]:
    database = tmp_path / "atlas.sqlite3"
    location = write_files(tmp_path / "repo", contents)
    build_tools(database).list_inventory(str(location))
    return database, location


def encode_term(term: str) -> str:
    return quote(term, safe="").replace("-", "%2D")


def lease_every_range(database: Path) -> list[Leased]:
    found: list[Leased] = []
    while True:
        try:
            found.append(build_tools(database).lease_range())
        except NothingLeft:
            return found


def build_counts(not_leased: int, held: int, waiting: int, changed: int, missing: int) -> Counts:
    return Counts(
        not_leased=not_leased,
        held=held,
        waiting_for_resolve=waiting,
        done=0,
        files_changed=changed,
        files_missing=missing,
        files_unreadable=0,
    )


def count_annotations(database: Path) -> int:
    with sqlite3.connect(database) as connection:
        (found,) = connection.execute("SELECT count(*) FROM annotation").fetchone()
    connection.close()
    return int(found)


@pytest.mark.parametrize(
    ("text", "limit", "expected"),
    [
        pytest.param("ab\ncd\nef\n", 6, ["ab\ncd\n", "ef\n"], id="cut-at-last-line-end"),
        pytest.param("ab\ncd\nef\n", 5, ["ab\n", "cd\n", "ef\n"], id="line-end-before-limit"),
        pytest.param("abcdefgh", 3, ["abc", "def", "gh"], id="long-line-cut-at-limit"),
        pytest.param("ab\ncdefgh\n", 4, ["ab\n", "cdef", "gh\n"], id="long-line-after-short"),
        pytest.param("caf\u00e9 \U0001f600\n", 6, ["caf\u00e9 \U0001f600", "\n"], id="code-points-not-bytes"),
        pytest.param("short\n", 100, ["short\n"], id="whole-file"),
    ],
)
@pytest.mark.parametrize("file", ["f.txt"])
def test_ranges_end_at_the_last_line_end_within_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, limit: int, expected: list[str], file: str
) -> None:
    """
    Arrange: one surveyed text file and DATA_ATLAS_RANGE_MAX.
    Act: lease ranges until none is left.
    Assert: each range ends at its last line end within the limit, or at the limit when a line is longer.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", str(limit))
    database, _ = survey_files(tmp_path, {file: text.encode()})

    result = [each.text for each in lease_every_range(database)]

    assert result == expected


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    text=st.text(alphabet=st.sampled_from(["a", "\u00e9", "\U0001f600", " ", "\n", "\r"]), min_size=1, max_size=60),
    limit=st.integers(min_value=1, max_value=12),
)
def test_ranges_cover_every_code_point_once(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch, text: str, limit: int
) -> None:
    """
    Arrange: one surveyed text file of generated text and a generated limit.
    Act: lease ranges until none is left.
    Assert: the ranges join to the whole text, and none is longer than the limit.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", str(limit))
    database, _ = survey_files(tmp_path_factory.mktemp("cover"), {"f.txt": text.encode()})

    result = [each.text for each in lease_every_range(database)]

    assert "".join(result) == text
    assert all(len(each) <= limit for each in result)


@pytest.mark.parametrize(
    ("contents", "expected"),
    [
        pytest.param({"a.txt": b"one\n", "b.png": b"\x89PNG\xff\x00"}, ["a.txt"], id="binary-left-out"),
        pytest.param({"empty.txt": b"", "ok.md": b"k"}, ["ok.md"], id="empty-left-out"),
        pytest.param({"bad.txt": b"ok \xc3\x28", "z/y.sql": b"select 1"}, ["z/y.sql"], id="bad-utf8-left-out"),
    ],
)
def test_only_text_files_are_leased(tmp_path: Path, contents: dict[str, bytes], expected: list[str]) -> None:
    """
    Arrange: a surveyed folder with text files and files that are empty or not UTF-8.
    Act: lease ranges until none is left.
    Assert: each leased range is of a text file, in the mark stage, with its absolute path.
    """
    database, location = survey_files(tmp_path, contents)

    result = lease_every_range(database)

    assert [each.path for each in result] == [str(location / name) for name in expected]
    assert {each.stage for each in result} == {Stage.MARK}


@pytest.mark.parametrize("text", ["alpha\n"])
@pytest.mark.parametrize("lease", ["60"])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_held_range_is_not_leased_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clock: Clock, text: str, lease: str, file: str
) -> None:
    """
    Arrange: a surveyed file of one range, leased once.
    Act: ask for another range before the lease ends.
    Assert: nothing is left to lease.
    """
    monkeypatch.setenv("DATA_ATLAS_LEASE_SECONDS", lease)
    database, _ = survey_files(tmp_path, {file: text.encode()})
    build_tools(database, clock).lease_range()

    with pytest.raises(NothingLeft):
        build_tools(database, clock).lease_range()


@pytest.mark.parametrize("text", ["alpha\n"])
@pytest.mark.parametrize(("lease", "later"), [("60", 61.0), ("1", 1.0)])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_range_whose_lease_ended_is_leased_again_with_a_new_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, clock: Clock, text: str, lease: str, later: float, file: str
) -> None:
    """
    Arrange: a surveyed file of one range, leased once, and the clock moved to the end of the lease.
    Act: ask for a range.
    Assert: the same text comes back in the mark stage under a new R id.
    """
    monkeypatch.setenv("DATA_ATLAS_LEASE_SECONDS", lease)
    database, _ = survey_files(tmp_path, {file: text.encode()})
    first = build_tools(database, clock).lease_range()
    clock.now += timedelta(seconds=later)

    result = build_tools(database, clock).lease_range()

    assert (result.text, result.path, result.stage) == (first.text, first.path, Stage.MARK)
    assert result.range != first.range


@pytest.mark.parametrize("text", ["alpha beta\n"])
@pytest.mark.parametrize(("lease", "later"), [("60", 60.0), ("60", 600.0)])
@pytest.mark.parametrize("call", ["mark", "commit"])
@pytest.mark.parametrize("directive", ["text=alpha"])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_call_with_an_ended_lease_is_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    clock: Clock,
    text: str,
    lease: str,
    later: float,
    call: str,
    directive: str,
    file: str,
) -> None:
    """
    Arrange: a leased range and the clock moved to or past the end of its lease.
    Act: mark or commit the range.
    Assert: the call is refused because the lease ended, and nothing is stored.
    """
    monkeypatch.setenv("DATA_ATLAS_LEASE_SECONDS", lease)
    database, _ = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database, clock).lease_range()
    clock.now += timedelta(seconds=later)

    with pytest.raises(LeaseEnded):
        match call:
            case "mark":
                build_tools(database, clock).mark_range(leased.range, [directive])
            case _:
                build_tools(database, clock).commit_range(leased.range)
    assert count_annotations(database) == 0


@pytest.mark.parametrize("text", ["alpha beta\n"])
@pytest.mark.parametrize(("lease", "step"), [("60", 40.0)])
@pytest.mark.parametrize("directive", ["text=alpha"])
@pytest.mark.parametrize("file", ["f.txt"])
def test_each_successful_call_renews_the_lease(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    clock: Clock,
    text: str,
    lease: str,
    step: float,
    directive: str,
    file: str,
) -> None:
    """
    Arrange: a leased range, marked after part of its lease, with the clock moved past the first lease's end.
    Act: commit the range.
    Assert: the commit is accepted, because the mark renewed the lease.
    """
    monkeypatch.setenv("DATA_ATLAS_LEASE_SECONDS", lease)
    database, _ = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database, clock).lease_range()
    clock.now += timedelta(seconds=step)
    build_tools(database, clock).mark_range(leased.range, [directive])
    clock.now += timedelta(seconds=step)

    result = build_tools(database, clock).commit_range(leased.range)

    assert result.stage == Stage.RESOLVE


@pytest.mark.parametrize("text", ["alpha beta\n"])
@pytest.mark.parametrize(("lease", "step"), [("60", 40.0)])
@pytest.mark.parametrize("directive", ["text=gamma"])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_refused_call_does_not_renew_the_lease(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    clock: Clock,
    text: str,
    lease: str,
    step: float,
    directive: str,
    file: str,
) -> None:
    """
    Arrange: a leased range, a refused mark after part of its lease, and the clock moved past the lease's end.
    Act: commit the range.
    Assert: the commit is refused, because a refused call changes nothing.
    """
    monkeypatch.setenv("DATA_ATLAS_LEASE_SECONDS", lease)
    database, _ = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database, clock).lease_range()
    clock.now += timedelta(seconds=step)
    with pytest.raises(Refused):
        build_tools(database, clock).mark_range(leased.range, [directive])
    clock.now += timedelta(seconds=step)

    with pytest.raises(LeaseEnded):
        build_tools(database, clock).commit_range(leased.range)


@pytest.mark.parametrize("text", ["alpha beta\n"])
@pytest.mark.parametrize("after", [b"alpha BETA\n", b"alpha beta gamma\n"])
@pytest.mark.parametrize("call", ["mark", "commit"])
@pytest.mark.parametrize("directive", ["text=alpha"])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_call_after_the_file_changed_is_refused(
    tmp_path: Path, text: str, after: bytes, call: str, directive: str, file: str
) -> None:
    """
    Arrange: a leased range whose file is then rewritten with other bytes.
    Act: mark or commit the range.
    Assert: the call is refused because the file changed.
    """
    database, location = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database).lease_range()
    (location / file).write_bytes(after)

    with pytest.raises(FileChanged):
        match call:
            case "mark":
                build_tools(database).mark_range(leased.range, [directive])
            case _:
                build_tools(database).commit_range(leased.range)


@pytest.mark.parametrize("text", ["alpha beta\n"])
@pytest.mark.parametrize("directive", ["text=alpha"])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_call_after_the_file_was_removed_is_refused(tmp_path: Path, text: str, directive: str, file: str) -> None:
    """
    Arrange: a leased range whose file is then removed.
    Act: mark the range.
    Assert: the call is refused because the file is missing.
    """
    database, location = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database).lease_range()
    (location / file).unlink()

    with pytest.raises(FileMissing):
        build_tools(database).mark_range(leased.range, [directive])


@pytest.mark.parametrize("unknown", ["R1", "R42"])
@pytest.mark.parametrize("file", ["f.txt"])
@pytest.mark.parametrize("data", [b"alpha\n"])
def test_a_range_never_leased_is_refused(tmp_path: Path, unknown: str, file: str, data: bytes) -> None:
    """
    Arrange: a surveyed folder with no lease.
    Act: commit an R id.
    Assert: the call is refused because no lease_range call returned it.
    """
    database, _ = survey_files(tmp_path, {file: data})

    with pytest.raises(UnknownRange):
        build_tools(database).commit_range(unknown)


@pytest.mark.parametrize(
    ("text", "directives", "expected"),
    [
        pytest.param(
            "select cust_acct from CUST_ACCT;\n",
            ["text=cust_acct", "text=CUST_ACCT"],
            [["CUST_ACCT", "cust_acct"]],
            id="case-folded-into-one-item",
        ),
        pytest.param(
            "ledger, ledger; orders\n",
            ["text=ledger,-%2C", "text=%20-,ledger,-%3B", "text=orders"],
            [["ledger"], ["orders"]],
            id="one-item-per-name-quotes-a-set",
        ),
        pytest.param(
            "\uff21BC and ABC\n",
            ["text=%EF%BC%A1BC", "text=%20-,ABC"],
            [["ABC", "\uff21BC"]],
            id="nfkc",
        ),
    ],
)
@pytest.mark.parametrize("file", ["f.txt"])
def test_mark_replies_one_item_per_name(
    tmp_path: Path, text: str, directives: list[str], expected: list[list[str]], file: str
) -> None:
    """
    Arrange: a leased range.
    Act: mark directives whose quotes share names after normalization.
    Assert: the reply has one M item per normalized name, each with the set of its quotes.
    """
    database, _ = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database).lease_range()

    result = build_tools(database).mark_range(leased.range, directives)

    assert [each.quotes for each in result] == expected
    assert len({each.id for each in result}) == len(expected)


@pytest.mark.parametrize(("name", "text"), [("orders.sql", "see orders.sql first\n")])
@pytest.mark.parametrize("notes", ["notes.txt"])
@pytest.mark.parametrize("data", [b"select 1\n"])
def test_mark_gives_candidates_from_the_store(tmp_path: Path, name: str, text: str, notes: str, data: bytes) -> None:
    """
    Arrange: a surveyed folder whose text names one of its own files, and a leased range of that text.
    Act: mark the file name.
    Assert: the item's candidates include the file's entity, by its alias.
    """
    database, location = survey_files(tmp_path, {notes: text.encode(), name: data})
    leased = next(each for each in lease_every_range(database) if each.path.endswith(notes))

    [result] = build_tools(database).mark_range(leased.range, [f"text={encode_term(name)}"])

    assert str(location / name) in [each.label for each in result.candidates]


@pytest.mark.parametrize(("text", "directive"), [("alpha beta\n", "text=beta")])
@pytest.mark.parametrize("times", [2, 3])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_position_is_stored_once(tmp_path: Path, text: str, directive: str, times: int, file: str) -> None:
    """
    Arrange: a leased range.
    Act: mark the same directive in several calls.
    Assert: one annotation is stored, and every reply gives the same M item.
    """
    database, _ = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database).lease_range()

    result = {build_tools(database).mark_range(leased.range, [directive])[0].id for _ in range(times)}

    assert len(result) == 1
    assert count_annotations(database) == 1


@pytest.mark.parametrize(("text", "directive", "quote"), [("alpha beta\n", "text=beta", "beta")])
@pytest.mark.parametrize("file", ["f.txt"])
def test_marks_become_items_only_at_commit(tmp_path: Path, text: str, directive: str, quote: str, file: str) -> None:
    """
    Arrange: a leased range with one mark, not committed.
    Act: read the items, then commit and read them again.
    Assert: there is no item before the commit, and one item with the quote after it.
    """
    database, _ = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database).lease_range()
    build_tools(database).mark_range(leased.range, [directive])

    before = list_items(database)
    build_tools(database).commit_range(leased.range)
    after = list_items(database)

    assert before == []
    assert [[each.quote for each in kept.mentions] for kept in after] == [[quote]]


@pytest.mark.parametrize("text", ["alpha beta gamma\n"])
@pytest.mark.parametrize(("dropped", "redone"), [("text=alpha", "text=gamma")])
@pytest.mark.parametrize("later", [10_000.0])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_range_redone_after_its_lease_ended_keeps_only_the_committed_marks(
    tmp_path: Path, clock: Clock, text: str, dropped: str, redone: str, later: float, file: str
) -> None:
    """
    Arrange: a range marked under a lease that ended, then leased again.
    Act: mark it again under the new lease and commit.
    Assert: the items are the marks of the committing lease only.
    """
    database, _ = survey_files(tmp_path, {file: text.encode()})
    first = build_tools(database, clock).lease_range()
    build_tools(database, clock).mark_range(first.range, [dropped])
    clock.now += timedelta(seconds=later)
    second = build_tools(database, clock).lease_range()

    build_tools(database, clock).mark_range(second.range, [redone])
    build_tools(database, clock).commit_range(second.range)

    assert [(kept.range, kept.name) for kept in list_items(database)] == [(second.range, redone.removeprefix("text="))]


@pytest.mark.parametrize("text", ["alpha beta\n"])
@pytest.mark.parametrize("directive", ["text=alpha"])
@pytest.mark.parametrize("file", ["f.txt"])
def test_the_mark_stage_closes_at_commit(tmp_path: Path, text: str, directive: str, file: str) -> None:
    """
    Arrange: a leased range whose mark stage is committed.
    Act: mark the range again.
    Assert: the call is refused because the mark stage is closed.
    """
    database, _ = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database).lease_range()
    build_tools(database).commit_range(leased.range)

    with pytest.raises(MarkClosed):
        build_tools(database).mark_range(leased.range, [directive])


@pytest.mark.parametrize("text", ["ab\ncd\nef\n"])
@pytest.mark.parametrize("limit", ["3"])
@pytest.mark.parametrize("later", [10_000.0])
@pytest.mark.parametrize("file", ["f.txt"])
@pytest.mark.parametrize(
    "expected",
    [
        [
            build_counts(3, 0, 0, 0, 0),
            build_counts(2, 1, 0, 0, 0),
            build_counts(2, 1, 0, 0, 0),
            build_counts(2, 0, 1, 0, 0),
        ]
    ],
)
def test_status_counts_ranges_through_the_mark_stage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    clock: Clock,
    text: str,
    limit: str,
    later: float,
    expected: list[Counts],
    file: str,
) -> None:
    """
    Arrange: a file of three ranges.
    Act: read the status before any lease, after one lease, after its commit, and after the lease ended.
    Assert: the counts move from not leased to held to waiting for resolve.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", limit)
    database, _ = survey_files(tmp_path, {file: text.encode()})

    fresh = build_tools(database, clock).count_ranges()
    leased = build_tools(database, clock).lease_range()
    holding = build_tools(database, clock).count_ranges()
    build_tools(database, clock).commit_range(leased.range)
    committed = build_tools(database, clock).count_ranges()
    clock.now += timedelta(seconds=later)
    ended = build_tools(database, clock).count_ranges()

    assert [fresh, holding, committed, ended] == expected


@pytest.mark.parametrize("contents", [{"a.txt": b"a\n", "b.txt": b"b\n", "c.txt": b"c\n"}])
@pytest.mark.parametrize(
    ("rewritten", "data", "removed", "expected"), [("a.txt", b"other\n", "b.txt", build_counts(1, 0, 0, 1, 1))]
)
def test_status_counts_files_changed_or_missing(
    tmp_path: Path, contents: dict[str, bytes], rewritten: str, data: bytes, removed: str, expected: Counts
) -> None:
    """
    Arrange: three surveyed text files. One is rewritten and one is removed.
    Act: read the status.
    Assert: one file changed, one missing, and only the unchanged file's range counts as not leased.
    """
    database, location = survey_files(tmp_path, contents)
    (location / rewritten).write_bytes(data)
    (location / removed).unlink()

    result = build_tools(database).count_ranges()

    assert result == expected


def parametrize_nested() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        "locations",
        [
            pytest.param(order, id="-then-".join(order))
            for order in [*permutations(["r", "r/b"]), *permutations(["r", "r/b", "r/b/c"])]
        ],
    )


@parametrize_nested()
@pytest.mark.parametrize("contents", [{"r/b/x.txt": b"ab\ncd\n", "r/b/c/y.txt": b"ef\ngh\n"}])
@pytest.mark.parametrize("limit", ["3"])
def test_nested_surveys_lease_every_range(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    locations: tuple[str, ...],
    contents: dict[str, bytes],
    limit: str,
) -> None:
    """
    Arrange: nested folders with files of two ranges each, every folder surveyed, in each order.
    Act: lease until nothing is left.
    Assert: every range of every file is handed out once, with the file's absolute path.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", limit)
    database = tmp_path / "atlas.sqlite3"
    root = write_files(tmp_path, contents)
    for location in locations:
        build_tools(database).list_inventory(str(root / location))

    leases = lease_every_range(database)

    assert sorted((each.path, each.text) for each in leases) == sorted(
        (str(root / name), line) for name, data in contents.items() for line in data.decode().splitlines(keepends=True)
    )


@parametrize_nested()
@pytest.mark.parametrize("contents", [{"r/b/x.txt": b"ab\n", "r/b/c/y.txt": b"ef\n"}])
def test_nested_surveys_count_no_file_as_missing(
    tmp_path: Path, locations: tuple[str, ...], contents: dict[str, bytes]
) -> None:
    """
    Arrange: nested folders with files of one range each, every folder surveyed, in each order.
    Act: read the status.
    Assert: each file's range counts as not leased, and no file as changed or missing.
    """
    database = tmp_path / "atlas.sqlite3"
    root = write_files(tmp_path, contents)
    for location in locations:
        build_tools(database).list_inventory(str(root / location))

    result = build_tools(database).count_ranges()

    assert result == build_counts(len(contents), 0, 0, 0, 0)


@pytest.mark.parametrize(
    ("contents", "added", "limit", "texts"),
    [
        pytest.param({"a.txt": b"ab\n"}, {"b.txt": b"cd\nef\n"}, "3", ["cd\n", "ef\n"], id="two-ranges"),
        pytest.param({"a.txt": b"ab\n"}, {"c/d.txt": b"gh\n", "c/e.bin": b"\xff"}, "9", ["gh\n"], id="new-folder"),
    ],
)
def test_a_second_survey_gives_ranges_to_new_text_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    contents: dict[str, bytes],
    added: dict[str, bytes],
    limit: str,
    texts: list[str],
) -> None:
    """
    Arrange: a surveyed folder whose ranges are all held, that then gets new files.
    Act: survey it again.
    Assert: status counts the ranges of the new text files as not leased and the earlier ones as held, and
    lease_range hands out only the new ones.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", limit)
    database, location = survey_files(tmp_path, contents)
    before = lease_every_range(database)
    write_files(location, added)

    build_tools(database).list_inventory(str(location))

    assert build_tools(database).count_ranges() == build_counts(len(texts), len(before), 0, 0, 0)
    assert [each.text for each in lease_every_range(database)] == texts


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DATA_ATLAS_RANGE_MAX", "0"),
        ("DATA_ATLAS_RANGE_MAX", "2.5"),
        ("DATA_ATLAS_RANGE_MAX", "many"),
        ("DATA_ATLAS_LEASE_SECONDS", "-1"),
    ],
)
@pytest.mark.parametrize("file", ["f.txt"])
@pytest.mark.parametrize("data", [b"alpha\n"])
def test_a_bad_limit_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, value: str, file: str, data: bytes
) -> None:
    """
    Arrange: a surveyed folder and a setting that is not a number above 0, or not whole for the range size.
    Act: ask for a range.
    Assert: the call is refused and names the setting.
    """
    database, _ = survey_files(tmp_path, {file: data})
    monkeypatch.setenv(name, value)

    with pytest.raises(BadRuntimeSettings) as refused:
        build_tools(database).lease_range()

    assert [each.name for each in explain_settings(refused.value, get_variable_name)] == [name]


def run_worker(database: Path) -> list[str]:
    done: list[str] = []
    while True:
        try:
            leased = build_tools(database).lease_range()
        except NothingLeft:
            return done
        word = leased.text.split()[0]
        build_tools(database).mark_range(
            leased.range, [f"text={encode_term(word)}"] if leased.text.count(word) == 1 else []
        )
        build_tools(database).commit_range(leased.range)
        done.append(leased.text)


@pytest.mark.parametrize(("files", "lines", "workers"), [(6, 5, 4), (12, 2, 8)])
@pytest.mark.parametrize("limit", ["12"])
def test_parallel_workers_each_take_a_range_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: int, lines: int, workers: int, limit: str
) -> None:
    """
    Arrange: a surveyed folder of several files of several lines, and a small range size.
    Act: run workers in parallel. Each leases, marks and commits until nothing is left.
    Assert: every range was committed by exactly one worker, and status counts each as held for its resolve stage.
    """
    monkeypatch.setenv("DATA_ATLAS_RANGE_MAX", limit)
    contents = {f"f{file}.txt": "".join(f"w{file}x{line}\n" for line in range(lines)).encode() for file in range(files)}
    database, _ = survey_files(tmp_path, contents)
    total = build_tools(database).count_ranges().not_leased

    with ThreadPoolExecutor(max_workers=workers) as pool:
        result = [text for done in pool.map(run_worker, [database] * workers) for text in done]

    assert len(result) == total
    assert sorted("".join(result).splitlines()) == sorted(
        line for data in contents.values() for line in data.decode().splitlines()
    )
    assert build_tools(database).count_ranges() == build_counts(0, total, 0, 0, 0)


async def run_mcp_round(directives: list[str]) -> tuple[JsonValue, JsonValue, JsonValue]:
    async with Client(build_environment_server()) as client:
        leased = await client.call_tool("lease_range", {})
        match leased.structured_content:
            case {"range": str(bound)}:
                marked = await client.call_tool("mark", {"range": bound, "directives": directives})
            case other:
                pytest.fail(f"unexpected reply {other}")
        counted = await client.call_tool("status", {})
        return leased.structured_content, marked.structured_content, counted.structured_content


@pytest.mark.parametrize(("text", "directives"), [("cust_acct = CUST_ACCT\n", ["text=cust_acct", "text=CUST_ACCT"])])
@pytest.mark.parametrize("file", ["f.txt"])
@pytest.mark.parametrize(
    ("bound", "stage", "replied", "status_after"),
    [
        (
            "R1",
            "mark",
            [{"id": "M1", "quotes": ["CUST_ACCT", "cust_acct"]}],
            {
                "not_leased": 0,
                "held": 1,
                "waiting_for_resolve": 0,
                "done": 0,
                "files_changed": 0,
                "files_missing": 0,
                "files_unreadable": 0,
            },
        )
    ],
)
def test_the_tools_reply_through_the_server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    directives: list[str],
    file: str,
    bound: str,
    stage: str,
    replied: list[JsonValue],
    status_after: dict[str, int],
) -> None:
    """
    Arrange: a surveyed file and the database setting.
    Act: lease a range, mark it and read the status through the MCP server.
    Assert: the lease has an R id, stage, path and text. The mark reply has one M item with both quotes. The status
    gives counts only, with the one range held.
    """
    database, location = survey_files(tmp_path, {file: text.encode()})
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    leased, marked, counted = asyncio.run(run_mcp_round(directives))

    assert leased == {"range": bound, "stage": stage, "path": str(location / file), "text": text}
    assert marked == {"result": replied}
    assert counted == status_after


@pytest.mark.parametrize(
    ("target", "link", "data"),
    [("real.txt", "alias.txt", b"content\n"), ("docs/a.md", "b.md", b"# A\n")],
)
def test_a_symbolic_link_is_not_leased(tmp_path: Path, target: str, link: str, data: bytes) -> None:
    """
    Arrange: a surveyed folder with a text file and a symbolic link to it.
    Act: lease ranges until none is left.
    Assert: only the target's text is leased.
    """
    location = write_files(tmp_path / "repo", {target: data})
    (location / link).symlink_to(location / target)
    database = tmp_path / "atlas.sqlite3"
    build_tools(database).list_inventory(str(location))

    result = [each.path for each in lease_every_range(database)]

    assert result == [str(location / target)]


@pytest.mark.parametrize(("words", "threads"), [(12, 8), (30, 4)])
@pytest.mark.parametrize("file", ["f.txt"])
def test_parallel_marks_on_one_range_lose_no_writes(tmp_path: Path, words: int, threads: int, file: str) -> None:
    """
    Arrange: one leased range of distinct words.
    Act: mark each word in its own call, the calls in parallel threads, then commit.
    Assert: every word is one item with one mention.
    """
    text = " ".join(f"w{word}y" for word in range(words)) + "\n"
    database, _ = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database).lease_range()
    sent = [f"text=w{word}y" for word in range(words)]

    with ThreadPoolExecutor(max_workers=threads) as pool:
        list(pool.map(build_tools(database).mark_range, [leased.range] * len(sent), [[one] for one in sent]))
    build_tools(database).commit_range(leased.range)

    assert sorted((kept.name, len(kept.mentions)) for kept in list_items(database)) == sorted(
        (one.removeprefix("text="), 1) for one in sent
    )


@pytest.mark.parametrize(("text", "names", "edged"), [("alpha beta alpha\n", ["text=beta"], "text=alpha-,%20beta")])
@pytest.mark.parametrize("file", ["f.txt"])
def test_one_occurrence_is_one_mention(tmp_path: Path, text: str, names: list[str], edged: str, file: str) -> None:
    """
    Arrange: a leased range marked once at a name.
    Act: mark the same occurrence again with a span that begins with white space.
    Assert: the call is refused, and one annotation is stored.
    """
    database, _ = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database).lease_range()
    build_tools(database).mark_range(leased.range, names)

    with pytest.raises(Refused):
        build_tools(database).mark_range(leased.range, [edged])

    assert count_annotations(database) == len(names)


@pytest.mark.parametrize(("text", "nested"), [("customer account\n", ["text=customer%20account", "text=account"])])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_name_inside_another_is_its_own_mention(tmp_path: Path, text: str, nested: list[str], file: str) -> None:
    """
    Arrange: a leased range with a name that holds another name.
    Act: mark both names.
    Assert: each is its own item.
    """
    database, _ = survey_files(tmp_path, {file: text.encode()})
    leased = build_tools(database).lease_range()

    result = build_tools(database).mark_range(leased.range, nested)

    assert len(result) == len(nested)


@pytest.mark.parametrize(("file", "text", "table"), [("a.txt", "alpha\n", "listed_text")])
def test_a_database_without_the_text_table_still_leases(tmp_path: Path, file: str, text: str, table: str) -> None:
    """
    Arrange: a surveyed file in a database from before the table of text files.
    Act: lease a range.
    Assert: the range holds the text of the file.
    """
    database, _ = survey_files(tmp_path, {file: text.encode()})
    with sqlite3.connect(database) as connection:
        connection.execute(f"DROP TABLE {table}")
    connection.close()

    result = build_tools(database).lease_range()

    assert result.text == text
