from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

from agent_skills_mcp.atlas import chunks, counting, lookup, search, terms
from agent_skills_mcp.atlas.editing import Create
from agent_skills_mcp.atlas.mcp import (
    count_ranges,
    get_entities,
    lease_range,
    list_inventory,
    merge_entities,
    search_entities,
)
from agent_skills_mcp.atlas.records import build_server_agent

from .reads import write_edits
from .tools import open_store, run_tool


def create_entities(database: Path, names: list[tuple[str, str]]) -> list[str]:
    store = open_store(database)
    return write_edits(
        store,
        build_server_agent(),
        [Create(label=label, description=description) for label, description in names],
    )


def run_once_after(monkeypatch: pytest.MonkeyPatch, owner: ModuleType, name: str, action: Callable[[], object]) -> None:
    original = getattr(owner, name)
    waiting = [action]

    def call(*args: object) -> object:
        result = original(*args)
        if waiting:
            waiting.pop()()
        return result

    monkeypatch.setattr(owner, name, call)


@pytest.mark.parametrize("names", [[("ledger", "a table"), ("orders", "a file")]])
def test_entity_merged_during_a_read_is_answered_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, names: list[tuple[str, str]]
) -> None:
    """
    Arrange: two entities, and another worker that merges them after the read has followed the redirects.
    Act: read the second entity.
    Assert: the reply has its label and its description from before the merge. The next read follows the redirect.
    """
    database = tmp_path / "atlas.sqlite3"
    kept, gone = create_entities(database, names)
    run_once_after(
        monkeypatch,
        lookup,
        terms.follow_redirects.__name__,
        lambda: run_tool(database, merge_entities, [kept, gone]),
    )

    [result] = run_tool(database, get_entities, [gone])
    [after] = run_tool(database, get_entities, [gone])

    assert (result.id, result.label, result.description) == (gone, *names[1])
    assert (after.id, after.redirected_from) == (kept, gone)


@pytest.mark.parametrize("names", [[("ledger", "a table"), ("orders", "a file")]])
def test_entity_merged_during_a_search_is_answered_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, names: list[tuple[str, str]]
) -> None:
    """
    Arrange: two entities, and another worker that merges them after the search has found the second one.
    Act: search for the second entity.
    Assert: the reply has its label and its description from before the merge.
    """
    database = tmp_path / "atlas.sqlite3"
    kept, gone = create_entities(database, names)
    run_once_after(
        monkeypatch, search, search.find_exact.__name__, lambda: run_tool(database, merge_entities, [kept, gone])
    )

    [result] = run_tool(database, search_entities, names[1][0])

    assert (result.id, result.label, result.description) == (gone, *names[1])


@pytest.mark.parametrize(("name", "text"), [("f.txt", "see ledger\n")])
def test_range_leased_during_status_is_counted_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, text: str
) -> None:
    """
    Arrange: a surveyed file, and another worker that leases its range while status reads the database.
    Act: count the ranges.
    Assert: the lease is not blocked, the range counts once as not leased, and the next status counts it as held.
    """
    database, location = tmp_path / "atlas.sqlite3", tmp_path / "repo"
    location.mkdir()
    (location / name).write_text(text, encoding="utf-8")
    run_tool(database, list_inventory, str(location))
    run_once_after(monkeypatch, counting, chunks.list_cut_versions.__name__, lambda: run_tool(database, lease_range))

    result = run_tool(database, count_ranges)
    after = run_tool(database, count_ranges)

    assert (result.not_leased, result.held) == (1, 0)
    assert (after.not_leased, after.held) == (0, 1)
