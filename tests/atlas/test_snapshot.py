from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import Connection, Engine, event

from agent_skills_mcp.atlas.tools.entities import get_entities, merge_entities, search_entities
from agent_skills_mcp.atlas.tools.extraction import count_ranges

from .files import survey_files
from .ranges import lease_next_range
from .tools import open_store, run_tool
from .writes import create_entities


def run_after_the_first_select(engine: Engine, table: str, action: Callable[[], object]) -> None:
    waiting = [action]

    def notice(_connection: Connection, _cursor: object, statement: str, *_rest: object) -> None:
        if waiting and f"FROM {table}" in statement:
            waiting.pop()()

    event.listen(engine, "after_cursor_execute", notice)


@pytest.mark.parametrize(("names", "table"), [([("ledger", "a table"), ("orders", "a file")], "entity")])
def test_entity_merged_during_a_read_is_answered_as_it_was(
    tmp_path: Path, names: list[tuple[str, str]], table: str
) -> None:
    """
    Arrange: two entities, and another worker that merges them after the first select on that table by the read.
    Act: read the second entity.
    Assert: the reply has its label and its description from before the merge. The next read follows the redirect.
    """
    database = tmp_path / "atlas.sqlite3"
    kept, gone = create_entities(open_store(database), names)
    run_after_the_first_select(open_store(database), table, lambda: run_tool(database, merge_entities, [kept, gone]))

    [result] = run_tool(database, get_entities, [gone]).result
    [after] = run_tool(database, get_entities, [gone]).result

    assert (result.id, result.label, result.description) == (gone, *names[1])
    assert (after.id, after.redirected_from) == (kept, gone)


@pytest.mark.parametrize(("names", "table"), [([("ledger", "a table"), ("orders", "a file")], "name")])
def test_entity_merged_during_a_search_is_answered_as_it_was(
    tmp_path: Path, names: list[tuple[str, str]], table: str
) -> None:
    """
    Arrange: two entities, and another worker that merges them after the first select on that table by the search.
    Act: search for the second entity.
    Assert: the reply has its label and its description from before the merge.
    """
    database = tmp_path / "atlas.sqlite3"
    kept, gone = create_entities(open_store(database), names)
    run_after_the_first_select(open_store(database), table, lambda: run_tool(database, merge_entities, [kept, gone]))

    [result] = run_tool(database, search_entities, names[1][0]).result

    assert (result.id, result.label, result.description) == (gone, *names[1])


@pytest.mark.parametrize(("name", "text", "table"), [("f.txt", "see ledger\n", "chunk")])
def test_range_leased_during_status_is_counted_as_it_was(tmp_path: Path, name: str, text: str, table: str) -> None:
    """
    Arrange: a surveyed file, and another worker that leases its range while status reads the database.
    Act: count the ranges.
    Assert: the lease is not blocked, the range counts once as not leased, and the next status counts it as held.
    """
    database, _ = survey_files(tmp_path, {name: text})
    run_after_the_first_select(open_store(database), table, lambda: lease_next_range(database))

    result = run_tool(database, count_ranges)
    after = run_tool(database, count_ranges)

    assert (result.not_leased, result.held) == (1, 0)
    assert (after.not_leased, after.held) == (0, 1)
