from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import pytest
from pydantic import JsonValue
from pydantic_core import PydanticSerializationError
from sqlalchemy import Column, Delete, Insert, MetaData, Table, Text, Update, delete, insert, update
from sqlalchemy.dialects import sqlite

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.database.engine import build_engine, execute_each
from agent_skills_mcp.atlas.database.opening import require_database
from agent_skills_mcp.atlas.errors.database import NoDatabase
from agent_skills_mcp.atlas.models.changes import Agent
from agent_skills_mcp.atlas.models.inventory import Kind, State
from agent_skills_mcp.atlas.orm.base import JSONSQLAdapter
from agent_skills_mcp.atlas.tools.extraction import count_ranges, lease_range

from .files import survey_files, write_files
from .ranges import lease_next_range
from .reads import list_rows
from .tools import call_store, call_tool, open_store, run_tool, survey_location


@pytest.mark.parametrize("contents", [{"f.txt": "see ledger\n"}])
@pytest.mark.parametrize("seconds", ["0.05"])
@pytest.mark.parametrize(
    ("tool", "arguments", "said"),
    [
        pytest.param(
            "lease_range",
            {},
            "Error calling tool 'lease_range': {database} cannot be used. database is locked",
            id="lease",
        ),
        pytest.param(
            "merge_entities",
            {"entities": ["Q1", "Q2"]},
            "Error calling tool 'merge_entities': {database} cannot be used. database is locked",
            id="merge",
        ),
    ],
)
def test_a_call_on_a_locked_database_ends_with_the_words_of_sqlite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    contents: dict[str, str],
    seconds: str,
    tool: str,
    arguments: dict[str, JsonValue],
    said: str,
) -> None:
    """
    Arrange: a surveyed folder, another call that holds the write lock, and a short wait for it.
    Act: call a writing tool through the MCP server.
    Assert: the reply is an error with the path and no SQL.
    """
    database, _ = survey_files(tmp_path, contents)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    monkeypatch.setenv("DATA_ATLAS_BUSY_TIMEOUT_SECONDS", seconds)

    with open_store(database).begin():
        failed, _, message = call_tool(tool, arguments)

    assert (failed, message) == (True, said.format(database=database))


@pytest.mark.parametrize(("name", "table", "column"), [("other.sqlite3", "setting", "body")])
@pytest.mark.parametrize("said", ["{database} does not have the application id of Data Atlas"])
def test_a_foreign_table_with_a_name_of_ours_does_not_make_a_database_ours(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, table: str, column: str, said: str
) -> None:
    """
    Arrange: a database of another program that has a table named setting with other columns.
    Act: call a tool on it through the MCP server.
    Assert: the reply is an error that says that the file is not a Data Atlas database.
    """
    Table(table, MetaData(), Column(column, Text)).create(build_engine(tmp_path / name, "rwc", 60))
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(tmp_path / name))

    failed, _, message = call_tool("count_ranges", {})

    assert failed
    assert said.format(database=tmp_path / name) in message


@pytest.mark.parametrize("contents", [{"f.txt": "see ledger\n"}])
def test_a_reading_tool_answers_while_another_call_writes(tmp_path: Path, contents: dict[str, str]) -> None:
    """
    Arrange: a surveyed folder, and another call that has set its files to not listed and not committed.
    Act: count the ranges, and count them again after the other call has committed.
    Assert: the first answer is the one from before the write. The second has no range to lease.
    """
    database, _ = survey_files(tmp_path, contents)
    before = run_tool(database, count_ranges)

    with open_store(database).connect() as other, other.begin() as held:
        other.execute(update(orm.File).where(orm.File.kind == Kind.FILE).values(state=State.UNLISTED))
        during = run_tool(database, count_ranges)
        held.commit()

    assert before.not_leased
    assert during == before
    assert not run_tool(database, count_ranges).not_leased


@pytest.mark.parametrize("folder", ["a%20b", "what?", "one#two", "with space", "50%", "%s"])
@pytest.mark.parametrize(("name", "text"), [("f.txt", "see ledger\n")])
def test_a_folder_name_with_special_characters_holds_a_database(
    tmp_path: Path, folder: str, name: str, text: str
) -> None:
    """
    Arrange: a folder with one file.
    Act: survey it with a database whose folder has characters that a URL or a settings file would read.
    Assert: the database is at that path, and the next call finds the range in it.
    """
    location = write_files(tmp_path / "repo", {name: text})
    database = tmp_path / folder / "atlas.sqlite3"

    survey_location(database, str(location))

    assert database.is_file()
    assert lease_next_range(database).text == text


@pytest.mark.parametrize("tool", [count_ranges, lease_range])
@pytest.mark.parametrize("folder", ["absent"])
def test_a_refused_call_makes_no_file_and_no_folder(tmp_path: Path, folder: str, tool: Callable[[], object]) -> None:
    """
    Arrange: a database path in a folder that is not there.
    Act: call a tool that needs a database.
    Assert: the call is refused, and the folder is still not there.
    """
    with pytest.raises(NoDatabase):
        run_tool(tmp_path / folder / "atlas.sqlite3", tool)

    assert not (tmp_path / folder).exists()


@pytest.mark.parametrize(("folder", "name"), [("held", "atlas.sqlite3")])
def test_a_database_in_a_closed_folder_is_not_called_missing(
    user_path: Path, close_path: Callable[[Path], Callable[[], None]], folder: str, name: str
) -> None:
    """
    Arrange: a database in a closed folder.
    Act: require the database.
    Assert: the answer is the refusal of the system, not that the database is missing.
    """
    open_store(user_path / folder / name)
    close_path(user_path / folder)

    with pytest.raises(PermissionError):
        require_database(user_path / folder / name)


@pytest.mark.parametrize("contents", [{"f.txt": "see ledger\n"}])
@pytest.mark.parametrize("callers", [8])
def test_calls_at_the_same_time_on_one_engine_all_answer(
    tmp_path: Path, contents: dict[str, str], callers: int
) -> None:
    """
    Arrange: a surveyed folder.
    Act: count its ranges from several threads at the same time.
    Assert: every call has the same answer.
    """
    database, _ = survey_files(tmp_path, contents)

    with ThreadPoolExecutor(callers) as pool:
        counted = list(pool.map(partial(run_tool, function=count_ranges), [database] * callers))

    assert counted == [run_tool(database, count_ranges)] * callers


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize("statement", [insert(orm.Name), update(orm.Setting).values(value="x"), delete(orm.Setting)])
def test_no_rows_change_nothing(tmp_path: Path, name: str, statement: Insert | Update | Delete) -> None:
    """
    Arrange: a new database.
    Act: run an insert, an update and a delete for a list of no rows.
    Assert: every row is as before.
    """
    store = open_store(tmp_path / name)
    before = call_store(store, list_rows)

    call_store(store, execute_each, statement, [])

    assert call_store(store, list_rows) == before


@pytest.mark.parametrize("wrong", ["a name", 7])
def test_a_column_refuses_a_value_of_another_type(wrong: object) -> None:
    """
    Arrange: the column type of an agent.
    Act: write a value that is no agent.
    Assert: it is refused.
    """
    with pytest.raises(PydanticSerializationError):
        JSONSQLAdapter[object](Agent).process_bind_param(wrong, sqlite.dialect())


@pytest.mark.parametrize(("name", "wrong"), [("atlas.sqlite3", "a name")])
def test_a_value_of_another_type_fails_without_sql(tmp_path: Path, name: str, wrong: str) -> None:
    """
    Arrange: a new database.
    Act: insert a change whose agent is no agent.
    Assert: the error is the one of the column and not the one that SQLAlchemy puts around it.
    """
    store = open_store(tmp_path / name)

    with pytest.raises(PydanticSerializationError), store.begin() as connection:
        connection.execute(insert(orm.Change).values(agent=wrong))
