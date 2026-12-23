from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import timedelta
from pathlib import Path

import pytest

from agent_skills_mcp.atlas import log
from agent_skills_mcp.atlas.chunks import LeaseEnded
from agent_skills_mcp.atlas.decisions import Created, New
from agent_skills_mcp.atlas.inventory import Reason
from agent_skills_mcp.atlas.mcp import (
    commit_range,
    lease_range,
    mark_range,
    merge_entities,
    resolve_range,
    tag_inventory,
)
from agent_skills_mcp.atlas.records import Change
from agent_skills_mcp.atlas.tagging import Tag

from .tools import Clock, call_store, open_store, run_tool, survey_location


def survey_folder(tmp_path: Path, contents: dict[str, str]) -> tuple[Path, Path]:
    database, location = tmp_path / "atlas.sqlite3", tmp_path / "repo"
    for name, text in contents.items():
        (location / name).parent.mkdir(parents=True, exist_ok=True)
        (location / name).write_text(text, encoding="utf-8")
    survey_location(database, str(location))
    return database, location


def list_changes(database: Path) -> list[Change]:
    store = open_store(database)
    return call_store(store, log.list_changes)


def tag_every_file(database: Path, location: Path) -> None:
    listed = survey_location(database, str(location)).result
    run_tool(
        database,
        tag_inventory,
        str(location),
        [Tag(entry=each.entry, reason=next(iter(Reason))) for each in listed],
    )


def merge_every_file_name(database: Path, location: Path) -> None:
    leased = run_tool(database, lease_range)
    items = run_tool(database, mark_range, leased.range, ["text=ledger", "text=orders", "text=items"])
    run_tool(database, commit_range, leased.range)
    decided = run_tool(
        database,
        resolve_range,
        leased.range,
        [Created(create=New(item=each.id, label=each.quotes[0], description=str(location))) for each in items],
    )
    run_tool(database, merge_entities, [each.entity for each in decided.decided])


def mark_once(database: Path, leased: str, directive: str) -> None:
    run_tool(database, mark_range, leased, [directive])


def commit_once(database: Path, leased: str, _directive: str) -> None:
    run_tool(database, commit_range, leased)


@pytest.mark.parametrize("contents", [{"db/a.sql": "ledger orders items\n", "db/b.sql": "ledger\n"}])
def test_every_change_of_a_survey_has_one_time(tmp_path: Path, contents: dict[str, str]) -> None:
    """
    Arrange: a new database.
    Act: survey a folder.
    Assert: the changes have two times. One is of the database and the other is of the survey.
    """
    open_store(tmp_path / "atlas.sqlite3")

    database, _ = survey_folder(tmp_path, contents)

    assert len({each.at for each in list_changes(database)}) == 2


@pytest.mark.parametrize("contents", [{"db/a.sql": "ledger orders items\n", "db/b.sql": "ledger\n"}])
@pytest.mark.parametrize(
    ("work", "calls"),
    [pytest.param(tag_every_file, 1, id="tag"), pytest.param(merge_every_file_name, 2, id="resolve-and-merge")],
)
def test_every_change_of_a_call_has_one_time(
    tmp_path: Path, contents: dict[str, str], work: Callable[[Path, Path], None], calls: int
) -> None:
    """
    Arrange: a surveyed folder.
    Act: run calls that each write more than one change.
    Assert: the changes have as many times as there were calls that write to the log.
    """
    database, location = survey_folder(tmp_path, contents)
    known = len(list_changes(database))

    work(database, location)

    made = list_changes(database)[known:]
    assert len(made) > calls
    assert len({each.at for each in made}) == calls


@pytest.mark.parametrize("contents", [{"a.txt": "alpha beta\n"}])
@pytest.mark.parametrize("directive", ["text=alpha"])
@pytest.mark.parametrize(("blocked", "later"), [(0.3, 10_000.0)])
@pytest.mark.parametrize(
    "call",
    [
        pytest.param(mark_once, id="mark"),
        pytest.param(commit_once, id="commit"),
    ],
)
def test_a_lease_that_ends_while_the_call_waits_for_the_lock_is_refused(
    tmp_path: Path,
    clock: Clock,
    contents: dict[str, str],
    directive: str,
    blocked: float,
    later: float,
    call: Callable[[Path, str, str], None],
) -> None:
    """
    Arrange: a leased range, and another worker that holds the write lock until the lease has ended.
    Act: mark or commit the range while the lock is held.
    Assert: the call waits, and is then refused because the lease ended. Another worker gets the range.
    """
    database, _ = survey_folder(tmp_path, contents)
    leased = run_tool(database, lease_range)

    with ThreadPoolExecutor() as pool, open_store(database).connect() as other:
        held = other.begin()
        running = pool.submit(call, database, leased.range, directive)
        waiting = wait([running], timeout=blocked).not_done
        clock.now += timedelta(seconds=later)
        held.commit()
        with pytest.raises(LeaseEnded):
            running.result()

    assert waiting == {running}
    assert run_tool(database, lease_range).text == leased.text
