from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import pytest
from pydantic_core import PydanticSerializationError
from sqlalchemy import Delete, Insert, Update, delete, insert, update
from sqlalchemy.dialects import sqlite

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.database.rows import execute_each
from agent_skills_mcp.atlas.models.changes import Agent
from agent_skills_mcp.atlas.orm.base import JSONSQLAdapter
from agent_skills_mcp.atlas.tools.extraction import count_ranges

from .files import survey_files, write_files
from .ranges import lease_next_range
from .reads import list_rows
from .tools import build_settings, call_store, run_tool, survey_location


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
    settings = build_settings(tmp_path / folder / "atlas.sqlite3")

    survey_location(settings, str(location))

    assert settings.database.is_file()
    assert lease_next_range(settings).text == text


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
    settings, _ = survey_files(tmp_path, contents)

    with ThreadPoolExecutor(callers) as pool:
        counted = list(pool.map(partial(run_tool, function=count_ranges), [settings] * callers))

    assert counted == [run_tool(settings, count_ranges)] * callers


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize("statement", [insert(orm.Name), update(orm.Setting).values(value="x"), delete(orm.Setting)])
def test_no_rows_change_nothing(tmp_path: Path, name: str, statement: Insert | Update | Delete) -> None:
    """
    Arrange: a new database.
    Act: run an insert, an update and a delete for a list of no rows.
    Assert: every row is as before.
    """
    store = build_settings(tmp_path / name).engine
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
