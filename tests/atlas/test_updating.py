import multiprocessing
import sqlite3
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, wait
from contextlib import closing
from functools import partial
from pathlib import Path

import pytest
from sqlalchemy import Engine

from agent_skills_mcp.atlas import opening
from agent_skills_mcp.atlas.db import BrokenKey, build_engine, read_revision
from agent_skills_mcp.atlas.listing import record_listing
from agent_skills_mcp.atlas.mcp import count_ranges, get_mentions, search_entities
from agent_skills_mcp.atlas.settings import DatabaseSettings

from .later import read_revisions_in
from .ranges import fill_database
from .reads import list_rows
from .tools import call_store, open_store, run_tool, watch_write_lock

type Release = Callable[..., Path]


def dump_database(database: Path) -> list[str]:
    with closing(sqlite3.connect(database)) as connection:
        return list(connection.iterdump())


def read_strictness(database: Path, table: str) -> list[tuple[int]]:
    with closing(sqlite3.connect(database)) as connection:
        return connection.execute(f"SELECT strict FROM pragma_table_list WHERE name = '{table}'").fetchall()


def fail_after_step(patched: pytest.MonkeyPatch, step: str) -> None:
    original = getattr(opening, step)

    def fail_after(*args: object) -> None:
        original(*args)
        raise OSError

    patched.setattr(opening, step, fail_after)


def parametrize_steps() -> pytest.MarkDecorator:
    return pytest.mark.parametrize("step", ["upgrade_tables", "check_foreign_keys"])


@pytest.mark.parametrize(("listed", "closed"), [(["a.sql"], ["closed"])])
@pytest.mark.parametrize(
    "recorded",
    [
        (
            "change",
            "reference",
            "entity",
            "counter",
            "chunk",
            "lease",
            "stage_commit",
            "annotation",
            "item",
            "mention",
            "decision",
            "listed_text",
            "latest_listing",
            "unopened",
        )
    ],
)
def test_an_update_keeps_every_row(
    tmp_path: Path, release_revision: Release, listed: list[str], closed: list[str], recorded: tuple[str, ...]
) -> None:
    """
    Arrange: a database with resolved files and a path that a survey could not open, and a later version whose
    revision makes the table of annotations again.
    Act: open the database with the later version.
    Assert: it is at the later revision, and every table has the rows that it had.
    """
    database, location = fill_database(tmp_path)
    store = open_store(database)
    call_store(store, record_listing, location, listed, closed)
    before = call_store(store, list_rows)
    release_revision()

    updated = open_store(database)

    assert call_store(updated, read_revision) == "later"
    assert all(before[table] for table in recorded)
    assert call_store(updated, list_rows) == before


@pytest.mark.parametrize(("label", "table"), [("ledger", "annotation")])
def test_an_updated_database_answers(tmp_path: Path, release_revision: Release, label: str, table: str) -> None:
    """
    Arrange: a database with resolved files, and a later version that makes the table of annotations again.
    Act: get the mentions of an entity with the later version.
    Assert: they are the same as before, and the new table is STRICT.
    """
    database, _ = fill_database(tmp_path)
    [entity] = [each.id for each in run_tool(database, search_entities, label)]
    before = run_tool(database, get_mentions, [entity])
    release_revision()

    after = run_tool(database, get_mentions, [entity])

    assert before
    assert after == before
    assert read_strictness(database, table) == [(1,)]


@parametrize_steps()
def test_an_update_that_fails_leaves_the_database_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release_revision: Release, step: str
) -> None:
    """
    Arrange: a database, a later version, and one step of its update that fails after its work.
    Act: open the database.
    Assert: the error arrives, and every table and row is as before.
    """
    database, _ = fill_database(tmp_path)
    before = dump_database(database)
    release_revision()
    fail_after_step(monkeypatch, step)

    with pytest.raises(OSError):
        open_store(database)

    assert dump_database(database) == before


@parametrize_steps()
def test_a_database_opens_after_an_update_that_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release_revision: Release, step: str
) -> None:
    """
    Arrange: a database, a later version, and an open during which one step of the update failed after its work.
    Act: open the database again.
    Assert: it is at the later revision.
    """
    database, _ = fill_database(tmp_path)
    release_revision()
    with monkeypatch.context() as patched:
        fail_after_step(patched, step)
        with pytest.raises(OSError):
            open_store(database)

    store = open_store(database)

    assert call_store(store, read_revision) == "later"


@pytest.mark.parametrize(("broken", "table"), [("DELETE FROM current", "current_reference")])
def test_a_revision_that_breaks_a_key_is_taken_back(
    tmp_path: Path, release_revision: Release, broken: str, table: str
) -> None:
    """
    Arrange: a database, and a later version whose revision removes the current statements and leaves their references.
    Act: open the database.
    Assert: the error names the table that points at the statements, and every row is as before.
    """
    database, _ = fill_database(tmp_path)
    before = dump_database(database)
    release_revision(broken)

    with pytest.raises(BrokenKey) as refused:
        open_store(database)

    assert refused.value.table == table
    assert dump_database(database) == before


def release_in_worker(folder: Path) -> None:
    read_revisions_in(pytest.MonkeyPatch(), folder)


@pytest.mark.parametrize("processes", [6])
def test_processes_that_update_one_database_at_once_all_answer(
    tmp_path: Path, release_revision: Release, processes: int
) -> None:
    """
    Arrange: a database and a later version.
    Act: count its ranges from several processes of the later version at the same time.
    Assert: every process gets the same answer, and the database is at the later revision.
    """
    database, _ = fill_database(tmp_path)
    folder = release_revision()

    with ProcessPoolExecutor(
        processes, multiprocessing.get_context("spawn"), initializer=release_in_worker, initargs=(folder,)
    ) as workers:
        counted = list(workers.map(partial(run_tool, function=count_ranges), [database] * processes))

    with build_engine(database, "rw", 60).begin() as connection:
        assert read_revision(connection) == "later"
    assert counted == [run_tool(database, count_ranges)] * processes


@pytest.mark.parametrize("databases", [12])
def test_threads_that_update_many_databases_at_once_all_succeed(
    tmp_path: Path, release_revision: Release, databases: int
) -> None:
    """
    Arrange: several databases and a later version.
    Act: open them all from threads of one process at the same time.
    Assert: each one is at the later revision.
    """
    paths = [tmp_path / f"{index}.sqlite3" for index in range(databases)]
    for path in paths:
        open_store(path)
    release_revision()

    with ThreadPoolExecutor(databases) as pool:
        stores: list[Engine] = list(pool.map(open_store, paths))

    assert {call_store(store, read_revision) for store in stores} == {"later"}


@pytest.mark.parametrize(("blocked", "limit"), [(0.3, 60)])
def test_a_reading_tool_updates_after_the_writer_that_it_waited_for(
    tmp_path: Path, release_revision: Release, blocked: float, limit: float
) -> None:
    """
    Arrange: a database, a later version, and another program that holds the write lock.
    Act: count the ranges, and let go of the lock while the call waits.
    Assert: the call waited, and then answers as before the update.
    """
    database, _ = fill_database(tmp_path)
    before = run_tool(database, count_ranges)
    release_revision()
    asked = watch_write_lock(build_engine(database, "rw", DatabaseSettings(database=database).busy_timeout_seconds))

    with closing(sqlite3.connect(database, isolation_level=None)) as other, ThreadPoolExecutor() as pool:
        other.execute("BEGIN IMMEDIATE")
        running = pool.submit(run_tool, database, count_ranges)
        started = asked.wait(limit)
        waiting = wait([running], timeout=blocked).not_done
        other.execute("COMMIT")
        result = running.result()

    assert started
    assert waiting == {running}
    assert before.done
    assert result == before
