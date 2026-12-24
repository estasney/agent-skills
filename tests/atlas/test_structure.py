from collections.abc import Callable
from functools import partial
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, TextClause, event, text
from sqlalchemy.exc import IntegrityError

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
from .ranges import build_create, build_match, lease_next_range, resolve_every_range
from .tools import build_settings, run_tool, survey_location


def create_by_classes(path: Path) -> Engine:
    return build_settings(path).get_engine()


def create_by_revisions(path: Path) -> Engine:
    config = Config()
    config.set_main_option("script_location", "agent_skills_mcp.atlas.database:migrations")
    engine = create_database_engine(path)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    return engine


def parametrize_authors() -> pytest.MarkDecorator:
    return pytest.mark.parametrize("create", [create_by_classes, create_by_revisions])


def read_rows(engine: Engine, statement: TextClause) -> list[tuple[object, ...]]:
    with engine.begin() as connection:
        return [tuple(row) for row in connection.execute(statement)]


def describe_columns(engine: Engine, table: str) -> list[tuple[object, ...]]:
    return sorted(read_rows(engine, text("SELECT * FROM pragma_table_xinfo(:table)").bindparams(table=table)), key=repr)


def describe_keys(engine: Engine, table: str) -> list[tuple[object, ...]]:
    return read_rows(
        engine,
        text(
            'SELECT seq, "table", "from", "to", on_update, on_delete, match FROM pragma_foreign_key_list(:table) '
            'ORDER BY "from", "table", seq'
        ).bindparams(table=table),
    )


def describe_indexes(engine: Engine, table: str) -> list[tuple[object, ...]]:
    return read_rows(
        engine,
        text(
            "SELECT CASE i.origin WHEN 'c' THEN i.name END, i.\"unique\", i.origin, i.partial, x.seqno, x.name "
            "FROM pragma_index_list(:table) i, pragma_index_info(i.name) x ORDER BY 3, 1, "
            "(SELECT group_concat(name) FROM pragma_index_info(i.name)), 5"
        ).bindparams(table=table),
    )


def describe_structure(engine: Engine) -> dict[str, object]:
    tables = read_rows(
        engine,
        text(
            "SELECT name, type, ncol, wr, strict FROM pragma_table_list "
            "WHERE schema = 'main' AND name != 'alembic_version' ORDER BY name"
        ),
    )
    names = [str(name) for name, *_ in tables]
    return {
        "tables": tables,
        "columns": {name: describe_columns(engine, name) for name in names},
        "keys": {name: describe_keys(engine, name) for name in names},
        "indexes": {name: describe_indexes(engine, name) for name in names},
        "triggers and search tables": read_rows(
            engine,
            text(
                "SELECT name, tbl_name, sql FROM sqlite_master "
                "WHERE type = 'trigger' OR sql LIKE 'CREATE VIRTUAL TABLE%' ORDER BY name"
            ),
        ),
    }


@pytest.mark.parametrize(("classes", "revisions"), [("classes.sqlite3", "revisions.sqlite3")])
def test_the_classes_and_the_revisions_make_the_same_structure(tmp_path: Path, classes: str, revisions: str) -> None:
    """
    Arrange: no database.
    Act: create one from the classes and one from the revisions.
    Assert: both have the same tables, columns, keys, indexes, triggers and search tables.
    """
    by_classes = create_by_classes(tmp_path / classes)
    by_revisions = create_by_revisions(tmp_path / revisions)

    assert describe_structure(by_classes) == describe_structure(by_revisions)


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize("prefixes", [("sqlite_", "alembic_", "name_words", "name_grams")])
def test_every_table_is_strict(tmp_path: Path, name: str, prefixes: tuple[str, ...]) -> None:
    """
    Arrange: no database.
    Act: create one.
    Assert: every table is STRICT, except those of SQLite, of Alembic and of the full-text search.
    """
    engine = build_settings(tmp_path / name).get_engine()

    tables = read_rows(engine, text("SELECT name, strict FROM pragma_table_list WHERE schema = 'main'"))
    assert [table for table, strict in tables if not strict and not str(table).startswith(prefixes)] == []


def fill_database(database: Path, create: Callable[[Path], Engine]) -> Engine:
    create(database).dispose()
    settings = build_settings(database)
    location = write_files(
        database.parent / "repo", {"a.sql": "a\nsee ledger\n", "b.sql": "see orders\n", "c.bin": b"\x00\xff"}
    )
    survey_location(settings, str(location))
    resolve_every_range(settings, ["text=ledger", "text=orders"], None, "a database table")
    return settings.get_engine()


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
    tmp_path: Path, create: Callable[[Path], Engine], name: str, statement: str
) -> None:
    """
    Arrange: a new database with the rows of resolved files.
    Act: write a value that is not allowed, or change or remove a record.
    Assert: SQLite refuses the statement.
    """
    engine = fill_database(tmp_path / name, create)

    with pytest.raises(IntegrityError), engine.begin() as connection:
        connection.execute(text(statement))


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
    tmp_path: Path, create: Callable[[Path], Engine], name: str, statement: str
) -> None:
    """
    Arrange: a new database with the rows of resolved files.
    Act: through a connection of the engine, write an id that no row has, or remove a row that others point at.
    Assert: SQLite refuses the statement for its foreign key.
    """
    engine = fill_database(tmp_path / name, create)

    with pytest.raises(IntegrityError, match="FOREIGN KEY"), engine.begin() as connection:
        connection.execute(text(statement))


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize(
    "expected", [{"PRAGMA foreign_keys": 1, "PRAGMA journal_mode": "wal", "PRAGMA synchronous": 1}]
)
def test_the_connection_of_an_engine_has_the_pragmas(tmp_path: Path, name: str, expected: dict[str, object]) -> None:
    """
    Arrange: a new database.
    Act: read the pragmas through a connection of its engine.
    Assert: foreign keys are checked, the journal is a write-ahead log, and synchronous is NORMAL.
    """
    with build_settings(tmp_path / name).get_engine().begin() as connection:
        found = {statement: connection.execute(text(statement)).scalar_one() for statement in expected}

    assert found == expected


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize(
    ("statement", "count"),
    [
        (
            "WITH found(name, value) AS (SELECT 'colour', 'green') INSERT INTO setting SELECT name, value FROM found",
            "SELECT count(*) FROM setting WHERE name = 'colour'",
        )
    ],
)
def test_a_failed_transaction_keeps_no_write_that_starts_with_a_query(
    tmp_path: Path, name: str, statement: str, count: str
) -> None:
    """
    Arrange: a new database.
    Act: in one transaction of its engine, run a write that starts with WITH, and then fail.
    Assert: the database has no row of that write.
    """
    engine = build_settings(tmp_path / name).get_engine()

    with pytest.raises(LookupError), engine.begin() as connection:
        connection.execute(text(statement))
        raise LookupError

    with engine.begin() as connection:
        assert connection.execute(text(count)).scalar_one() == 0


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


def recreate_indexes(engine: Engine, order: Callable[[list[str]], list[str]]) -> None:
    with engine.begin() as connection:
        indexes = {
            str(name): str(sql)
            for name, sql in connection.execute(
                text("SELECT name, sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL ORDER BY name")
            )
        }
        for name in indexes:
            connection.execute(text(f"DROP INDEX {name}"))
        for name in order(list(indexes)):
            connection.execute(text(indexes[name]))


def list_scanned(engine: Engine, statement: str) -> set[str]:
    *parts, last = statement.split("?")
    named = "".join(f"{part}:v{index}" for index, part in enumerate(parts)) + last
    values: dict[str, None] = {f"v{index}": None for index in range(len(parts))}
    plan = read_rows(engine, text(f"EXPLAIN QUERY PLAN {named}").bindparams(**values))
    return {
        str(detail).split()[1] for *_, detail in plan if str(detail).startswith("SCAN")
    } & orm.Base.metadata.tables.keys()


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
    recreate_indexes(settings.get_engine(), order)

    assert [table for statement in issued for table in list_scanned(settings.get_engine(), statement)] == read_whole
