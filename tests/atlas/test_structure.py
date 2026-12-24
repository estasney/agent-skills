import sqlite3
from collections.abc import Callable
from contextlib import closing
from functools import partial
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, event, text

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.database.engine import create_database_engine
from agent_skills_mcp.atlas.models.extraction import Decision
from agent_skills_mcp.atlas.models.inventory import Reason, Tag
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tools.entities import (
    edit_entity,
    get_entities,
    get_mentions,
    merge_entities,
    search_entities,
)
from agent_skills_mcp.atlas.tools.extraction import commit, count_ranges, lease_range, mark, resolve, revise
from agent_skills_mcp.atlas.tools.inventory import tag_inventory

from .files import survey_files, write_files
from .ranges import build_create, build_match, fill_database, lease_next_range
from .tools import build_settings, create_database, run_tool, survey_location


def create_by_classes(path: Path) -> None:
    create_database(path)


def build_migration_config() -> Config:
    config = Config()
    config.set_main_option("script_location", "agent_skills_mcp.atlas.database:migrations")
    return config


def create_by_revisions(path: Path) -> None:
    config = build_migration_config()
    with create_database_engine(path).begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


def parametrize_authors() -> pytest.MarkDecorator:
    return pytest.mark.parametrize("create", [create_by_classes, create_by_revisions])


def read_rows(database: Path, statement: str, *values: object) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(database)) as connection, connection:
        return connection.execute(statement, values).fetchall()


def describe_columns(database: Path, table: str) -> list[tuple[object, ...]]:
    return sorted(read_rows(database, "SELECT * FROM pragma_table_xinfo(?)", table), key=repr)


def describe_keys(database: Path, table: str) -> list[tuple[object, ...]]:
    return read_rows(
        database,
        'SELECT seq, "table", "from", "to", on_update, on_delete, match FROM pragma_foreign_key_list(?) '
        'ORDER BY "from", "table", seq',
        table,
    )


def describe_indexes(database: Path, table: str) -> list[tuple[object, ...]]:
    return read_rows(
        database,
        "SELECT CASE i.origin WHEN 'c' THEN i.name END, i.\"unique\", i.origin, i.partial, x.seqno, x.name "
        "FROM pragma_index_list(?) i, pragma_index_info(i.name) x ORDER BY 3, 1, "
        "(SELECT group_concat(name) FROM pragma_index_info(i.name)), 5",
        table,
    )


def describe_structure(database: Path) -> dict[str, object]:
    tables = read_rows(
        database,
        "SELECT name, type, ncol, wr, strict FROM pragma_table_list "
        "WHERE schema = 'main' AND name != 'alembic_version' ORDER BY name",
    )
    names = [str(name) for name, *_ in tables]
    return {
        "tables": tables,
        "columns": {name: describe_columns(database, name) for name in names},
        "keys": {name: describe_keys(database, name) for name in names},
        "indexes": {name: describe_indexes(database, name) for name in names},
        "triggers and search tables": read_rows(
            database,
            "SELECT name, tbl_name, sql FROM sqlite_master "
            "WHERE type = 'trigger' OR sql LIKE 'CREATE VIRTUAL TABLE%' ORDER BY name",
        ),
    }


@pytest.mark.parametrize(("classes", "revisions"), [("classes.sqlite3", "revisions.sqlite3")])
def test_the_classes_and_the_revisions_make_the_same_structure(tmp_path: Path, classes: str, revisions: str) -> None:
    """
    Arrange: no database.
    Act: create one from the classes and one from the revisions.
    Assert: both have the same tables, columns, keys, indexes, triggers and search tables.
    """
    create_by_classes(tmp_path / classes)
    create_by_revisions(tmp_path / revisions)

    assert describe_structure(tmp_path / classes) == describe_structure(tmp_path / revisions)


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize("prefixes", [("sqlite_", "name_words", "name_grams")])
def test_every_table_is_strict(tmp_path: Path, name: str, prefixes: tuple[str, ...]) -> None:
    """
    Arrange: no database.
    Act: create one.
    Assert: every table is STRICT, except those of SQLite and of its full-text search.
    """
    create_database(tmp_path / name)

    tables = read_rows(tmp_path / name, "SELECT name, strict FROM pragma_table_list WHERE schema = 'main'")
    assert [table for table, strict in tables if not strict and not str(table).startswith(prefixes)] == []


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize(
    "statement",
    [
        pytest.param("UPDATE chunk SET stage = 'other'", id="stage"),
        pytest.param("UPDATE file SET kind = 'link'", id="kind"),
        pytest.param("UPDATE file SET state = 'gone' WHERE kind = 'file'", id="state"),
        pytest.param("UPDATE file SET state = NULL WHERE kind = 'file'", id="file-without-a-state"),
        pytest.param("UPDATE file SET version = NULL WHERE kind = 'file'", id="file-without-a-version"),
        pytest.param("UPDATE file SET state = 'listed' WHERE kind = 'directory'", id="folder-with-a-state"),
        pytest.param("UPDATE file SET reason = 'doc' WHERE kind = 'directory'", id="folder-with-a-reason"),
        pytest.param("UPDATE item SET entity = NULL", id="decided-without-an-entity"),
        pytest.param("UPDATE item SET decided_in = NULL", id="entity-without-a-decision"),
        pytest.param("UPDATE item SET committed = 0", id="decided-before-the-commit"),
        pytest.param("UPDATE change SET entity = 1", id="change"),
        pytest.param("DELETE FROM change", id="change-removed"),
    ],
)
@parametrize_authors()
def test_the_database_refuses_a_bad_value_and_a_rewritten_record(
    tmp_path: Path, create: Callable[[Path], None], name: str, statement: str
) -> None:
    """
    Arrange: a new database with the rows of resolved files.
    Act: write a value that is not allowed, or change or remove a record.
    Assert: SQLite refuses the statement.
    """
    copy_filled_rows(tmp_path, tmp_path / name, create)

    with pytest.raises(sqlite3.IntegrityError):
        read_rows(tmp_path / name, statement)


def copy_filled_rows(folder: Path, database: Path, create: Callable[[Path], None]) -> None:
    filled, _ = fill_database(folder / "filled")
    create(database)
    with closing(sqlite3.connect(database, isolation_level=None)) as connection:
        connection.execute("ATTACH ? AS filled", (str(filled.database),))
        for table in (
            "entity",
            "name",
            "trigram",
            "file",
            "version",
            "chunk",
            "lease",
            "item",
            "mention",
            "change",
            "survey",
            "unopened",
        ):
            connection.execute(f"INSERT INTO {table} SELECT * FROM filled.{table}")


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize(
    ("add", "allow", "remove"),
    [
        (
            "INSERT INTO change (entity, agent, at, body) VALUES (1, '', '', '') RETURNING number",
            "DROP TRIGGER change_never_removed",
            "DELETE FROM change WHERE number = ?",
        )
    ],
)
@parametrize_authors()
def test_the_number_of_a_removed_last_change_is_not_given_again(
    tmp_path: Path, create: Callable[[Path], None], name: str, add: str, allow: str, remove: str
) -> None:
    """
    Arrange: a new database, and a last change that is added and then removed.
    Act: add the change again.
    Assert: it has a higher number.
    """
    copy_filled_rows(tmp_path, tmp_path / name, create)
    [(first,)] = read_rows(tmp_path / name, add)
    read_rows(tmp_path / name, allow)
    read_rows(tmp_path / name, remove, first)

    [(second,)] = read_rows(tmp_path / name, add)

    assert int(str(second)) > int(str(first))


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_the_classes_and_the_revisions_agree(tmp_path: Path, name: str) -> None:
    """
    Arrange: a new database from the revisions.
    Act: ask Alembic to compare it with the classes.
    Assert: it finds no difference.
    """
    config = build_migration_config()
    create_by_revisions(tmp_path / name)

    with create_database_engine(tmp_path / name).begin() as connection:
        config.attributes["connection"] = connection
        command.check(config)


@parametrize_authors()
@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize(
    "statement",
    [
        pytest.param("UPDATE name SET entity = 999 WHERE id = 1", id="entity-of-a-name"),
        pytest.param("UPDATE entity SET merged_into = 999", id="kept-entity"),
        pytest.param("UPDATE file SET version = 999 WHERE kind = 'file'", id="version"),
        pytest.param(
            "UPDATE file SET version = (SELECT max(id) FROM version) WHERE entity = (SELECT min(file) FROM version)",
            id="version-of-another-file",
        ),
        pytest.param("UPDATE version SET file = 999", id="file"),
        pytest.param("UPDATE chunk SET version = 999 WHERE id = 1", id="version-of-a-chunk"),
        pytest.param("UPDATE item SET lease = 999", id="lease-of-an-item"),
        pytest.param("UPDATE item SET decided_in = 999", id="lease-of-a-decision"),
        pytest.param("UPDATE item SET entity = 999", id="entity-of-an-item"),
        pytest.param("UPDATE mention SET item = 999 WHERE id = 1", id="item"),
        pytest.param("DELETE FROM item", id="item-with-mentions"),
        pytest.param("INSERT INTO unopened VALUES ('/x', '/x/closed')", id="location"),
    ],
)
def test_the_database_refuses_an_id_that_does_not_exist(
    tmp_path: Path, create: Callable[[Path], None], name: str, statement: str
) -> None:
    """
    Arrange: a new database with the rows of resolved files.
    Act: write an id that no row has, or remove a row that others point at.
    Assert: SQLite refuses the statement for its foreign key.
    """
    copy_filled_rows(tmp_path, tmp_path / name, create)

    with closing(sqlite3.connect(tmp_path / name)) as connection:
        connection.execute("PRAGMA foreign_keys = ON")
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"), connection:
            connection.execute(statement)


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize(
    "expected",
    [{"PRAGMA foreign_keys": 1, "PRAGMA journal_mode": "wal", "PRAGMA synchronous": 1, "PRAGMA busy_timeout": 60000}],
)
def test_the_connection_of_an_engine_has_the_pragmas(tmp_path: Path, name: str, expected: dict[str, object]) -> None:
    """
    Arrange: a new database.
    Act: read the pragmas through a connection of its engine.
    Assert: foreign keys are checked, the journal is a write-ahead log, synchronous is NORMAL, and a call waits 60 seconds for a lock.
    """
    with build_settings(tmp_path / name).engine.begin() as connection:
        found = {statement: connection.execute(text(statement)).scalar_one() for statement in expected}

    assert found == expected


def list_statements(work: Callable[[], None]) -> list[str]:
    """Run the work and give each different select, update and delete that it issues."""
    issued: dict[str, None] = {}

    def note(_connection: object, _cursor: object, statement: str, *_rest: object) -> None:
        if statement.startswith(("SELECT", "WITH", "UPDATE", "DELETE")):
            issued[statement] = None

    event.listen(Engine, "before_cursor_execute", note)
    try:
        work()
    finally:
        event.remove(Engine, "before_cursor_execute", note)
    return list(issued)


def call_every_tool(settings: Settings, location: Path) -> None:
    leased = lease_next_range(settings)
    items = [each.id for each in run_tool(settings, mark, leased.range, ["text=ledger", "text=orders"]).result]
    run_tool(settings, commit, leased.range)
    decisions: list[Decision] = [build_create(item, f"thing {item}", "a settings table") for item in items]
    one, other = [each.entity for each in run_tool(settings, resolve, leased.range, decisions).decided]
    run_tool(settings, commit, leased.range)
    write_files(location, {"a.sql": "a new text", "new/d.sql": "a new file"})
    survey_location(settings, str(location))
    run_tool(settings, tag_inventory, str(location), [Tag(entry="a.sql", reason=Reason.SOURCE)])
    run_tool(settings, lease_range)
    run_tool(settings, count_ranges)
    run_tool(settings, revise, [build_match(items[0], other)])
    run_tool(settings, edit_entity, one, label="ledgers", description="a table", aliases=["books"])
    run_tool(settings, merge_entities, [one, other])
    run_tool(settings, get_entities, [one, other])
    run_tool(settings, get_mentions, [one])
    for name in ("ledgers", "ledgre"):
        run_tool(settings, search_entities, name)


def recreate_indexes(database: Path, order: Callable[[list[str]], list[str]]) -> None:
    written = "SELECT name, sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL ORDER BY name"
    indexes = {str(name): str(sql) for name, sql in read_rows(database, written)}
    with closing(sqlite3.connect(database)) as connection:
        for name in indexes:
            connection.execute(f"DROP INDEX {name}")
        for name in order(list(indexes)):
            connection.execute(indexes[name])


def list_scanned(database: Path, statement: str) -> set[str]:
    values = [None] * statement.count("?")
    plan = [str(detail) for *_, detail in read_rows(database, f"EXPLAIN QUERY PLAN {statement}", *values)]
    return {step.split()[1] for step in plan if step.startswith("SCAN")} & orm.Base.metadata.tables.keys()


@pytest.mark.parametrize("order", [sorted, partial(sorted, reverse=True)], ids=["by-name", "reversed"])
@pytest.mark.parametrize("contents", [{"a.sql": "see ledger and orders", "b/c.sql": "see stock"}])
@pytest.mark.parametrize("read_whole", [["file", "file", "file"]], ids=["the-lease-and-the-two-counts"])
def test_the_tools_read_no_table_from_end_to_end(
    tmp_path: Path, contents: dict[str, str], order: Callable[[list[str]], list[str]], read_whole: list[str]
) -> None:
    """
    Arrange: a surveyed folder, every statement that the tools issue on it, and the indexes made in one order or the
    other.
    Act: ask SQLite how it runs each statement.
    Assert: each step uses an index. Only the select of the lease and the two of the count go through a whole table, the
    one of the files.
    """
    settings, location = survey_files(tmp_path, contents)
    issued = list_statements(lambda: call_every_tool(settings, location))
    recreate_indexes(settings.database, order)

    assert [table for statement in issued for table in list_scanned(settings.database, statement)] == read_whole
