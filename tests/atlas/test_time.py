from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import timedelta
from pathlib import Path

import pytest
from time_machine import Traveller

from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.models.inventory import Reason, Tag
from agent_skills_mcp.atlas.tools.entities import merge_entities
from agent_skills_mcp.atlas.tools.extraction import commit, mark, resolve
from agent_skills_mcp.atlas.tools.inventory import tag_inventory

from .files import survey_files
from .ranges import build_create, commit_once, lease_next_range, mark_once
from .reads import list_changes
from .tools import open_store, run_tool, survey_location, watch_write_lock


def tag_every_file(database: Path, location: Path) -> None:
    listed = survey_location(database, str(location)).result
    run_tool(
        database,
        tag_inventory,
        str(location),
        [Tag(entry=each.entry, reason=next(iter(Reason))) for each in listed],
    )


def merge_every_file_name(database: Path, location: Path) -> None:
    leased = lease_next_range(database)
    items = run_tool(database, mark, leased.range, ["text=ledger", "text=orders", "text=items"]).result
    run_tool(database, commit, leased.range)
    decided = run_tool(
        database,
        resolve,
        leased.range,
        [build_create(each.id, each.quotes[0], str(location)) for each in items],
    )
    run_tool(database, merge_entities, [each.entity for each in decided.decided])


@pytest.mark.parametrize("contents", [{"db/a.sql": "ledger orders items\n", "db/b.sql": "ledger\n"}])
def test_every_change_of_a_survey_has_one_time(tmp_path: Path, contents: dict[str, str]) -> None:
    """
    Arrange: a new database.
    Act: survey a folder.
    Assert: the changes have one time.
    """
    open_store(tmp_path / "atlas.sqlite3")

    database, _ = survey_files(tmp_path, contents)

    assert len({each.at for each in list_changes(database)}) == 1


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
    database, location = survey_files(tmp_path, contents)
    known = len(list_changes(database))

    work(database, location)

    made = list_changes(database)[known:]
    assert len(made) > calls
    assert len({each.at for each in made}) == calls


@pytest.mark.parametrize("said", ["seconds ago"])
@pytest.mark.parametrize("contents", [{"a.txt": "alpha beta\n"}])
@pytest.mark.parametrize("directive", ["text=alpha"])
@pytest.mark.parametrize(("blocked", "limit", "later"), [(0.3, 60, 10_000.0)])
@pytest.mark.parametrize(
    "call",
    [
        pytest.param(mark_once, id="mark"),
        pytest.param(commit_once, id="commit"),
    ],
)
def test_a_lease_that_ends_while_the_call_waits_for_the_lock_is_refused(
    tmp_path: Path,
    clock: Traveller,
    contents: dict[str, str],
    directive: str,
    blocked: float,
    limit: float,
    later: float,
    call: Callable[[Path, int, str], object],
    said: str,
) -> None:
    """
    Arrange: a leased range, and another worker that holds the write lock until the lease has ended.
    Act: mark or commit the range while the lock is held.
    Assert: the call waits, and is then refused because the lease ended. Another worker gets the range.
    """
    database, _ = survey_files(tmp_path, contents)
    leased = lease_next_range(database)

    with ThreadPoolExecutor() as pool, open_store(database).connect() as other:
        held = other.begin()
        asked = watch_write_lock(other.engine)
        running = pool.submit(call, database, leased.range, directive)
        started = asked.wait(limit)
        waiting = wait([running], timeout=blocked).not_done
        clock.shift(timedelta(seconds=later))
        held.commit()
        with pytest.raises(Refusal, match=said):
            running.result()

    assert started
    assert waiting == {running}
    assert lease_next_range(database).text == leased.text
