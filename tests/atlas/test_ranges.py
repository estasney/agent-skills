from collections.abc import Callable
from datetime import timedelta
from functools import partial
from itertools import permutations
from pathlib import Path

import hypothesis
import pytest
from fastmcp import Client
from fastmcp.client.transports import FastMCPTransport
from hypothesis import HealthCheck, given
from hypothesis import strategies as st
from pydantic import JsonValue
from time_machine import Traveller

from agent_skills_mcp.atlas.errors import ItemsRefused, Refusal
from agent_skills_mcp.atlas.models.extraction import Counts, NothingLeft, Stage
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tools.extraction import commit, count_ranges, lease_range, mark

from .files import survey_files, write_files
from .ranges import commit_once, lease_every_range, lease_next_range, mark_once
from .reads import list_items, list_rows
from .tools import build_settings, call_store, call_tool, run_tool, send_accepted, serve_together, survey_location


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


def count_mentions(settings: Settings) -> int:
    return len(call_store(settings.get_engine(), list_rows)["mention"])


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
    tmp_path: Path, text: str, limit: int, expected: list[str], file: str
) -> None:
    """
    Arrange: one surveyed text file and a range size.
    Act: lease ranges until none is left.
    Assert: each range ends at its last line end within the limit, or at the limit when a line is longer.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()}, range_max=limit)

    result = [each.text for each in lease_every_range(settings)]

    assert result == expected


@hypothesis.settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    text=st.text(alphabet=st.sampled_from(["a", "\u00e9", "\U0001f600", " ", "\n", "\r"]), min_size=1, max_size=60),
    limit=st.integers(min_value=1, max_value=12),
)
def test_ranges_cover_every_code_point_once(tmp_path_factory: pytest.TempPathFactory, text: str, limit: int) -> None:
    """
    Arrange: one surveyed text file of generated text and a generated limit.
    Act: lease ranges until none is left.
    Assert: the ranges join to the whole text, and none is longer than the limit.
    """
    folder = tmp_path_factory.mktemp("cover")
    settings, _ = survey_files(folder, {"f.txt": text.encode()}, range_max=limit)

    result = [each.text for each in lease_every_range(settings)]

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
    settings, location = survey_files(tmp_path, contents)

    result = lease_every_range(settings)

    assert [each.path for each in result] == [str(location / name) for name in expected]
    assert {each.stage for each in result} == {Stage.MARK}


@pytest.mark.parametrize("text", ["alpha\n"])
@pytest.mark.parametrize("lease", [60])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_held_range_is_not_leased_again(tmp_path: Path, clock: Traveller, text: str, lease: int, file: str) -> None:
    """
    Arrange: a surveyed file of one range, leased once.
    Act: ask for another range before the lease ends.
    Assert: nothing is left to lease.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()}, lease_seconds=lease)
    lease_next_range(settings)

    result = run_tool(settings, lease_range)

    assert result == NothingLeft()


@pytest.mark.parametrize("text", ["alpha\n"])
@pytest.mark.parametrize(("lease", "later"), [(60, 61.0), (1, 1.0)])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_range_whose_lease_ended_is_leased_again_with_a_new_id(
    tmp_path: Path, clock: Traveller, text: str, lease: int, later: float, file: str
) -> None:
    """
    Arrange: a surveyed file of one range, leased once, and the clock moved to the end of the lease.
    Act: ask for a range.
    Assert: the same text comes back in the mark stage under a new R id.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()}, lease_seconds=lease)
    first = lease_next_range(settings)
    clock.shift(timedelta(seconds=later))

    result = lease_next_range(settings)

    assert (result.text, result.path, result.stage) == (first.text, first.path, Stage.MARK)
    assert result.range != first.range


@pytest.mark.parametrize("said", ["seconds ago"])
@pytest.mark.parametrize("text", ["alpha beta\n"])
@pytest.mark.parametrize(("lease", "later"), [(60, 60.0), (60, 600.0)])
@pytest.mark.parametrize("call", [mark_once, commit_once])
@pytest.mark.parametrize("directive", ["text=alpha"])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_call_with_an_ended_lease_is_refused(
    tmp_path: Path,
    clock: Traveller,
    text: str,
    lease: int,
    later: float,
    call: Callable[[Settings, int, str], object],
    directive: str,
    file: str,
    said: str,
) -> None:
    """
    Arrange: a leased range and the clock moved to or past the end of its lease.
    Act: mark or commit the range.
    Assert: the call is refused because the lease ended, and nothing is stored.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()}, lease_seconds=lease)
    leased = lease_next_range(settings)
    clock.shift(timedelta(seconds=later))

    with pytest.raises(Refusal, match=said):
        call(settings, leased.range, directive)
    assert count_mentions(settings) == 0


@pytest.mark.parametrize("text", ["alpha beta\n"])
@pytest.mark.parametrize(("lease", "step"), [(60, 40.0)])
@pytest.mark.parametrize("directive", ["text=alpha"])
@pytest.mark.parametrize("file", ["f.txt"])
def test_each_successful_call_renews_the_lease(
    tmp_path: Path,
    clock: Traveller,
    text: str,
    lease: int,
    step: float,
    directive: str,
    file: str,
) -> None:
    """
    Arrange: a leased range, marked after part of its lease, with the clock moved past the first lease's end.
    Act: commit the range.
    Assert: the commit is accepted, because the mark renewed the lease.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()}, lease_seconds=lease)
    leased = lease_next_range(settings)
    clock.shift(timedelta(seconds=step))
    run_tool(settings, mark, leased.range, [directive])
    clock.shift(timedelta(seconds=step))

    result = run_tool(settings, commit, leased.range)

    assert result.stage == Stage.RESOLVE


@pytest.mark.parametrize("said", ["seconds ago"])
@pytest.mark.parametrize("text", ["alpha beta\n"])
@pytest.mark.parametrize(("lease", "step"), [(60, 40.0)])
@pytest.mark.parametrize("directive", ["text=gamma"])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_refused_call_does_not_renew_the_lease(
    tmp_path: Path,
    clock: Traveller,
    text: str,
    lease: int,
    step: float,
    directive: str,
    file: str,
    said: str,
) -> None:
    """
    Arrange: a leased range, a refused mark after part of its lease, and the clock moved past the lease's end.
    Act: commit the range.
    Assert: the commit is refused, because a refused call changes nothing.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()}, lease_seconds=lease)
    leased = lease_next_range(settings)
    clock.shift(timedelta(seconds=step))
    with pytest.raises(ItemsRefused):
        run_tool(settings, mark, leased.range, [directive])
    clock.shift(timedelta(seconds=step))

    with pytest.raises(Refusal, match=said):
        run_tool(settings, commit, leased.range)


@pytest.mark.parametrize("said", ["changed since"])
@pytest.mark.parametrize("text", ["alpha beta\n"])
@pytest.mark.parametrize("after", [b"alpha BETA\n", b"alpha beta gamma\n"])
@pytest.mark.parametrize("call", [mark_once, commit_once])
@pytest.mark.parametrize("directive", ["text=alpha"])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_call_after_the_file_changed_is_refused(
    tmp_path: Path,
    text: str,
    after: bytes,
    call: Callable[[Settings, int, str], object],
    directive: str,
    file: str,
    said: str,
) -> None:
    """
    Arrange: a leased range whose file is then rewritten with other bytes.
    Act: mark or commit the range.
    Assert: the call is refused because the file changed.
    """
    settings, location = survey_files(tmp_path, {file: text.encode()})
    leased = lease_next_range(settings)
    (location / file).write_bytes(after)

    with pytest.raises(Refusal, match=said):
        call(settings, leased.range, directive)


@pytest.mark.parametrize("said", ["is gone since"])
@pytest.mark.parametrize("text", ["alpha beta\n"])
@pytest.mark.parametrize("directive", ["text=alpha"])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_call_after_the_file_was_removed_is_refused(
    tmp_path: Path, text: str, directive: str, file: str, said: str
) -> None:
    """
    Arrange: a leased range whose file is then removed.
    Act: mark the range.
    Assert: the call is refused because the file is missing.
    """
    settings, location = survey_files(tmp_path, {file: text.encode()})
    leased = lease_next_range(settings)
    (location / file).unlink()

    with pytest.raises(Refusal, match=said):
        run_tool(settings, mark, leased.range, [directive])


@pytest.mark.parametrize("said", ["is not a range that lease_range returned"])
@pytest.mark.parametrize("unknown", [1, 42])
@pytest.mark.parametrize("file", ["f.txt"])
@pytest.mark.parametrize("data", [b"alpha\n"])
def test_a_range_never_leased_is_refused(tmp_path: Path, unknown: int, file: str, data: bytes, said: str) -> None:
    """
    Arrange: a surveyed folder with no lease.
    Act: commit an R id.
    Assert: the call is refused because no lease_range call returned it.
    """
    settings, _ = survey_files(tmp_path, {file: data})

    with pytest.raises(Refusal, match=said):
        run_tool(settings, commit, unknown)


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
    settings, _ = survey_files(tmp_path, {file: text.encode()})
    leased = lease_next_range(settings)

    result = run_tool(settings, mark, leased.range, directives).result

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
    settings, location = survey_files(tmp_path, {notes: text.encode(), name: data})
    leased = next(each for each in lease_every_range(settings) if each.path.endswith(notes))

    [result] = run_tool(settings, mark, leased.range, [f"text={name}"]).result

    assert str(location / name) in [each.label for each in result.candidates]


@pytest.mark.parametrize(("text", "directive"), [("alpha beta\n", "text=beta")])
@pytest.mark.parametrize("times", [2, 3])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_position_is_stored_once(tmp_path: Path, text: str, directive: str, times: int, file: str) -> None:
    """
    Arrange: a leased range.
    Act: mark the same directive in several calls.
    Assert: one mention is stored, and every reply gives the same M item.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()})
    leased = lease_next_range(settings)

    result = {run_tool(settings, mark, leased.range, [directive]).result[0].id for _ in range(times)}

    assert len(result) == 1
    assert count_mentions(settings) == 1


@pytest.mark.parametrize(("text", "directive", "quote"), [("alpha beta\n", "text=beta", "beta")])
@pytest.mark.parametrize("file", ["f.txt"])
def test_marks_become_items_only_at_commit(tmp_path: Path, text: str, directive: str, quote: str, file: str) -> None:
    """
    Arrange: a leased range with one mark, not committed.
    Act: read the items, then commit and read them again.
    Assert: there is no item before the commit, and one item with the quote after it.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()})
    leased = lease_next_range(settings)
    run_tool(settings, mark, leased.range, [directive])

    before = list_items(settings)
    run_tool(settings, commit, leased.range)
    after = list_items(settings)

    assert before == []
    assert [[each.quote for each in kept.mentions] for kept in after] == [[quote]]


@pytest.mark.parametrize("text", ["alpha beta gamma\n"])
@pytest.mark.parametrize(("dropped", "redone"), [("text=alpha", "text=gamma")])
@pytest.mark.parametrize("later", [10_000.0])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_range_redone_after_its_lease_ended_keeps_only_the_committed_marks(
    tmp_path: Path, clock: Traveller, text: str, dropped: str, redone: str, later: float, file: str
) -> None:
    """
    Arrange: a range marked under a lease that ended, then leased again.
    Act: mark it again under the new lease and commit.
    Assert: the items are the marks of the committing lease only.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()})
    first = lease_next_range(settings)
    run_tool(settings, mark, first.range, [dropped])
    clock.shift(timedelta(seconds=later))
    second = lease_next_range(settings)

    run_tool(settings, mark, second.range, [redone])
    run_tool(settings, commit, second.range)

    assert [(kept.lease, kept.name) for kept in list_items(settings)] == [(second.range, redone.removeprefix("text="))]


@pytest.mark.parametrize("said", ["It takes no more marks"])
@pytest.mark.parametrize("text", ["alpha beta\n"])
@pytest.mark.parametrize("directive", ["text=alpha"])
@pytest.mark.parametrize("file", ["f.txt"])
def test_the_mark_stage_closes_at_commit(tmp_path: Path, text: str, directive: str, file: str, said: str) -> None:
    """
    Arrange: a leased range whose mark stage is committed.
    Act: mark the range again.
    Assert: the call is refused because the mark stage is closed.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()})
    leased = lease_next_range(settings)
    run_tool(settings, commit, leased.range)

    with pytest.raises(Refusal, match=said):
        run_tool(settings, mark, leased.range, [directive])


def parametrize_three_ranges() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(("file", "text", "limit"), [("f.txt", "ab\ncd\nef\n", 3)])


@parametrize_three_ranges()
@pytest.mark.parametrize("expected", [build_counts(3, 0, 0, 0, 0)])
def test_status_counts_ranges_before_any_lease(
    tmp_path: Path, file: str, text: str, limit: int, expected: Counts
) -> None:
    """
    Arrange: a surveyed file of three ranges.
    Act: read the status.
    Assert: every range counts as not leased.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()}, range_max=limit)

    result = run_tool(settings, count_ranges)

    assert result == expected


@parametrize_three_ranges()
@pytest.mark.parametrize("expected", [build_counts(2, 1, 0, 0, 0)])
def test_status_counts_a_leased_range_as_held(
    tmp_path: Path, file: str, text: str, limit: int, expected: Counts
) -> None:
    """
    Arrange: a surveyed file of three ranges, one of them leased.
    Act: read the status.
    Assert: one range counts as held and two as not leased.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()}, range_max=limit)
    lease_next_range(settings)

    result = run_tool(settings, count_ranges)

    assert result == expected


@parametrize_three_ranges()
@pytest.mark.parametrize("expected", [build_counts(2, 1, 0, 0, 0)])
def test_status_counts_a_range_as_held_after_its_mark_commit(
    tmp_path: Path, file: str, text: str, limit: int, expected: Counts
) -> None:
    """
    Arrange: a surveyed file of three ranges, one of them leased with its mark stage committed.
    Act: read the status.
    Assert: the range still counts as held, because its lease has not ended.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()}, range_max=limit)
    run_tool(settings, commit, lease_next_range(settings).range)

    result = run_tool(settings, count_ranges)

    assert result == expected


@parametrize_three_ranges()
@pytest.mark.parametrize("later", [10_000.0])
@pytest.mark.parametrize("expected", [build_counts(2, 0, 1, 0, 0)])
def test_status_counts_a_range_as_waiting_for_resolve_when_its_lease_ended_after_the_mark_commit(
    tmp_path: Path, clock: Traveller, file: str, text: str, limit: int, later: float, expected: Counts
) -> None:
    """
    Arrange: a surveyed file of three ranges. One had its mark stage committed, and its lease has ended.
    Act: read the status.
    Assert: the range counts as waiting for resolve.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()}, range_max=limit)
    run_tool(settings, commit, lease_next_range(settings).range)
    clock.shift(timedelta(seconds=later))

    result = run_tool(settings, count_ranges)

    assert result == expected


@pytest.mark.parametrize("contents", [{"a.txt": b"a\n", "b.txt": b"b\n", "c.txt": b"c\n"}])
@pytest.mark.parametrize(
    ("rewritten", "data", "removed", "expected"), [("a.txt", b"other\n", "b.txt", build_counts(0, 1, 0, 1, 1))]
)
def test_status_counts_files_changed_or_missing(
    tmp_path: Path, contents: dict[str, bytes], rewritten: str, data: bytes, removed: str, expected: Counts
) -> None:
    """
    Arrange: three surveyed text files. One is rewritten and one is removed.
    Act: lease ranges until none is left, and read the status.
    Assert: one file changed, one missing, and only the unchanged file's range is held.
    """
    settings, location = survey_files(tmp_path, contents)
    (location / rewritten).write_bytes(data)
    (location / removed).unlink()

    lease_every_range(settings)

    result = run_tool(settings, count_ranges)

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
@pytest.mark.parametrize("limit", [3])
def test_nested_surveys_lease_every_range(
    tmp_path: Path,
    locations: tuple[str, ...],
    contents: dict[str, bytes],
    limit: int,
) -> None:
    """
    Arrange: nested folders with files of two ranges each, every folder surveyed, in each order.
    Act: lease until nothing is left.
    Assert: every range of every file is handed out once, with the file's absolute path.
    """
    settings = build_settings(tmp_path / "atlas.sqlite3", range_max=limit)
    root = write_files(tmp_path, contents)
    for location in locations:
        survey_location(settings, str(root / location))

    leases = lease_every_range(settings)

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
    settings = build_settings(tmp_path / "atlas.sqlite3")
    root = write_files(tmp_path, contents)
    for location in locations:
        survey_location(settings, str(root / location))

    result = run_tool(settings, count_ranges)

    assert result == build_counts(len(contents), 0, 0, 0, 0)


@pytest.mark.parametrize(
    ("contents", "added", "limit", "texts"),
    [
        pytest.param({"a.txt": b"ab\n"}, {"b.txt": b"cd\nef\n"}, 3, ["cd\n", "ef\n"], id="two-ranges"),
        pytest.param({"a.txt": b"ab\n"}, {"c/d.txt": b"gh\n", "c/e.bin": b"\xff"}, 9, ["gh\n"], id="new-folder"),
    ],
)
def test_a_second_survey_gives_ranges_to_new_text_files(
    tmp_path: Path,
    contents: dict[str, bytes],
    added: dict[str, bytes],
    limit: int,
    texts: list[str],
) -> None:
    """
    Arrange: a surveyed folder whose ranges are all held, that then gets new files.
    Act: survey it again.
    Assert: status counts the ranges of the new text files as not leased and the earlier ones as held, and
    lease_range hands out only the new ones.
    """
    settings, location = survey_files(tmp_path, contents, range_max=limit)
    before = lease_every_range(settings)
    write_files(location, added)

    survey_location(settings, str(location))

    assert run_tool(settings, count_ranges) == build_counts(len(texts), len(before), 0, 0, 0)
    assert [each.text for each in lease_every_range(settings)] == texts


async def run_worker(client: Client[FastMCPTransport]) -> list[str]:
    done: list[str] = []
    while True:
        match await send_accepted(client, "lease_range", {}):
            case {"range": str(leased), "text": str(text)}:
                word = text.split()[0]
                directives: list[JsonValue] = [f"text={word}"] if text.count(word) == 1 else []
                await send_accepted(client, "mark", {"range": leased, "directives": directives})
                await send_accepted(client, "commit", {"range": leased})
                done.append(text)
            case _:
                return done


@pytest.mark.parametrize(("files", "lines", "workers"), [(6, 5, 4), (12, 2, 8)])
@pytest.mark.parametrize("limit", [12])
def test_parallel_workers_each_take_a_range_once(
    tmp_path: Path, files: int, lines: int, workers: int, limit: int
) -> None:
    """
    Arrange: a surveyed folder of several files of several lines, and a small range size.
    Act: run workers on one server at the same time. Each leases, marks and commits until nothing is left.
    Assert: every range was committed by exactly one worker, and status counts each as held for its resolve stage.
    """
    contents = {f"f{file}.txt": "".join(f"w{file}x{line}\n" for line in range(lines)).encode() for file in range(files)}
    settings, _ = survey_files(tmp_path, contents, range_max=limit)
    total = run_tool(settings, count_ranges).not_leased

    result = [text for done in serve_together(settings, [run_worker] * workers) for text in done]

    assert len(result) == total
    assert sorted("".join(result).splitlines()) == sorted(
        line for data in contents.values() for line in data.decode().splitlines()
    )
    assert run_tool(settings, count_ranges) == build_counts(0, total, 0, 0, 0)


def parametrize_served_files() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(("file", "text"), [("f.txt", "cust_acct = CUST_ACCT\n")])


@parametrize_served_files()
@pytest.mark.parametrize(("bound", "stage"), [("R1", "mark")])
def test_lease_range_replies_through_the_server(tmp_path: Path, file: str, text: str, bound: str, stage: str) -> None:
    """
    Arrange: a surveyed file.
    Act: call lease_range through the MCP server.
    Assert: the reply has an R id, the stage, the path, the text and an empty list of items.
    """
    settings, location = survey_files(tmp_path, {file: text.encode()})

    failed, reply, said = call_tool(settings, "lease_range", {})

    assert not failed, said
    assert reply == {"range": bound, "stage": stage, "path": str(location / file), "text": text, "items": []}


@parametrize_served_files()
@pytest.mark.parametrize(
    ("directives", "expected"),
    [
        (
            ["text=cust_acct", "text=CUST_ACCT"],
            {"result": [{"id": "M1", "quotes": ["CUST_ACCT", "cust_acct"], "candidates": []}]},
        )
    ],
)
def test_mark_replies_through_the_server(
    tmp_path: Path, file: str, text: str, directives: list[JsonValue], expected: JsonValue
) -> None:
    """
    Arrange: a surveyed file with a leased range.
    Act: call mark through the MCP server with two spellings of one name.
    Assert: the reply has one M item with both quotes and no candidates.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()})
    leased = lease_next_range(settings)

    failed, reply, said = call_tool(
        settings, "mark", {"range": Letter.RANGE.format_id(leased.range), "directives": directives}
    )

    assert not failed, said
    assert reply == expected


@parametrize_served_files()
@pytest.mark.parametrize(
    "expected",
    [
        {
            "not_leased": 0,
            "held": 1,
            "waiting_for_resolve": 0,
            "done": 0,
            "files_changed": 0,
            "files_missing": 0,
            "files_unreadable": 0,
        }
    ],
)
def test_count_ranges_replies_through_the_server(tmp_path: Path, file: str, text: str, expected: JsonValue) -> None:
    """
    Arrange: a surveyed file with a leased range.
    Act: call count_ranges through the MCP server.
    Assert: the reply gives counts only, with the one range held.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()})
    lease_next_range(settings)

    failed, reply, said = call_tool(settings, "count_ranges", {})

    assert not failed, said
    assert reply == expected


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
    settings = build_settings(tmp_path / "atlas.sqlite3")
    survey_location(settings, str(location))

    result = [each.path for each in lease_every_range(settings)]

    assert result == [str(location / target)]


@pytest.mark.parametrize("words", [12, 30])
@pytest.mark.parametrize("file", ["f.txt"])
def test_parallel_marks_on_one_range_lose_no_writes(tmp_path: Path, words: int, file: str) -> None:
    """
    Arrange: one leased range of distinct words.
    Act: mark each word in its own call, the calls on one server at the same time, then commit.
    Assert: every word is one item with one mention.
    """
    text = " ".join(f"w{word}y" for word in range(words)) + "\n"
    settings, _ = survey_files(tmp_path, {file: text.encode()})
    leased = lease_next_range(settings)
    sent = [f"text=w{word}y" for word in range(words)]

    serve_together(
        settings,
        [
            partial(
                send_accepted,
                name="mark",
                arguments={"range": Letter.RANGE.format_id(leased.range), "directives": [one]},
            )
            for one in sent
        ],
    )
    run_tool(settings, commit, leased.range)

    assert sorted((kept.name, len(kept.mentions)) for kept in list_items(settings)) == sorted(
        (one.removeprefix("text="), 1) for one in sent
    )


@pytest.mark.parametrize(("text", "nested"), [("customer account\n", ["text=customer%20account", "text=account"])])
@pytest.mark.parametrize("file", ["f.txt"])
def test_a_name_inside_another_is_its_own_mention(tmp_path: Path, text: str, nested: list[str], file: str) -> None:
    """
    Arrange: a leased range with a name that holds another name.
    Act: mark both names.
    Assert: each is its own item.
    """
    settings, _ = survey_files(tmp_path, {file: text.encode()})
    leased = lease_next_range(settings)

    result = run_tool(settings, mark, leased.range, nested).result

    assert len(result) == len(nested)
