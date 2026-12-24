import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from functools import partial
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import Engine, event

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.database.engine import build_engine
from agent_skills_mcp.atlas.database.ownership import get_application_id
from agent_skills_mcp.atlas.database.revisions import build_migration_config, open_migration, upgrade_tables
from agent_skills_mcp.atlas.errors.database import ForeignDatabase
from agent_skills_mcp.atlas.models.extraction import Decision
from agent_skills_mcp.atlas.models.inventory import Reason, Tag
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
from .reads import list_changes, list_entities
from .tools import call_store, call_tool, open_store, run_export, run_tool, survey_location


def create_by_classes(path: Path) -> None:
    open_store(path)


def create_by_revisions(path: Path) -> None:
    with open_migration(build_engine(path, "rwc", 60)) as connection:
        upgrade_tables(connection)


def parametrize_authors() -> pytest.MarkDecorator:
    return pytest.mark.parametrize("create", [create_by_classes, create_by_revisions])


def read_stamp(path: Path) -> int:
    with sqlite3.connect(path) as connection:
        return int(connection.execute("PRAGMA application_id").fetchone()[0])


def write_other_program(path: Path, statements: list[str]) -> None:
    connection = sqlite3.connect(path, isolation_level=None)
    for statement in statements:
        connection.execute(statement)
    connection.close()


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_new_store_is_stamped_as_data_atlas(tmp_path: Path, name: str) -> None:
    """
    Arrange: no database file.
    Act: create a store.
    Assert: the file carries the Data Atlas application id.
    """
    open_store(tmp_path / name)

    assert read_stamp(tmp_path / name) == get_application_id()


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize(
    "statements",
    [
        pytest.param(["CREATE TABLE notes (body TEXT)"], id="tables, no application id"),
        pytest.param(["CREATE TABLE setting (name TEXT PRIMARY KEY, value TEXT)"], id="a table named like ours"),
        pytest.param(
            [
                "CREATE TABLE setting (name TEXT PRIMARY KEY, value TEXT)",
                "INSERT INTO setting VALUES ('base', 'urn:x:')",
            ],
            id="a base setting that is not Data Atlas",
        ),
        pytest.param(
            [
                "CREATE TABLE setting (name TEXT PRIMARY KEY, value TEXT)",
                "INSERT INTO setting VALUES ('mode', 'urn:data-atlas:')",
            ],
            id="a Data Atlas value under another setting",
        ),
        pytest.param(
            ["PRAGMA application_id = 1196444487", "CREATE TABLE features (id INTEGER)"], id="tables, other id"
        ),
        pytest.param(["PRAGMA application_id = 252006673"], id="other id, no tables"),
        pytest.param(
            [
                "CREATE TABLE alembic_version (version_num TEXT PRIMARY KEY)",
                "INSERT INTO alembic_version VALUES ('0002')",
            ],
            id="another program that uses Alembic",
        ),
    ],
)
def test_database_of_another_program_is_refused_and_unchanged(tmp_path: Path, name: str, statements: list[str]) -> None:
    """
    Arrange: a SQLite file that another program made. It has tables without the Data Atlas application id, or another
    program's application id.
    Act: open it as a store.
    Assert: the open raises ForeignDatabase that names the file, and the file's bytes are unchanged.
    """
    path = tmp_path / name
    write_other_program(path, statements)
    before = path.read_bytes()

    with pytest.raises(ForeignDatabase, match=str(path)):
        open_store(path)

    assert path.read_bytes() == before


def read_open_refusal(path: Path) -> str | None:
    try:
        open_store(path)
    except ForeignDatabase as error:
        return str(error)
    return None


@pytest.mark.parametrize(("paths", "openers"), [(20, 6)])
def test_parallel_openers_of_a_new_path_are_never_refused(tmp_path: Path, paths: int, openers: int) -> None:
    """
    Arrange: new database paths, and several openers for each path.
    Act: open each path from all of its openers at the same time.
    Assert: no opener is refused, and each path holds one stamped store with one base for the exported ids.
    """
    with ThreadPoolExecutor(openers) as pool:
        refusals = [
            each
            for index in range(paths)
            for each in pool.map(read_open_refusal, [tmp_path / f"{index}.sqlite3"] * openers)
            if each is not None
        ]

    assert refusals == []
    assert {read_stamp(tmp_path / f"{index}.sqlite3") for index in range(paths)} == {get_application_id()}
    assert all(
        len(read_rows(tmp_path / f"{index}.sqlite3", "SELECT value FROM setting WHERE name = 'base'")) == 1
        for index in range(paths)
    )


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize("statements", [pytest.param([], id="empty file"), pytest.param(["VACUUM"], id="no tables")])
def test_empty_database_becomes_a_store(tmp_path: Path, name: str, statements: list[str]) -> None:
    """
    Arrange: a SQLite file with no tables and no application id.
    Act: open it as a store.
    Assert: the store is created in it, with the Data Atlas application id, no entity and no change.
    """
    path = tmp_path / name
    write_other_program(path, statements)

    store = open_store(path)

    assert (call_store(store, list_entities), list_changes(path)) == ([], [])
    assert read_stamp(path) == get_application_id()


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
    open_store(tmp_path / name)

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
        connection.execute("ATTACH ? AS filled", (str(filled),))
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

    with build_engine(tmp_path / name, "rw", 60).begin() as connection:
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
@pytest.mark.parametrize("begin", ["BEGIN", "BEGIN IMMEDIATE"])
@pytest.mark.parametrize(
    "expected", [{"PRAGMA foreign_keys": 1, "PRAGMA journal_mode": "wal", "PRAGMA synchronous": 2}]
)
def test_the_connection_of_an_engine_has_the_pragmas(
    tmp_path: Path, name: str, begin: str, expected: dict[str, object]
) -> None:
    """
    Arrange: a new database, and its engine for a reading or a writing tool.
    Act: read the pragmas through a connection of that engine.
    Assert: foreign keys are checked, the journal is a write-ahead log, and each commit is synchronized to disk.
    """
    engine = open_store(tmp_path / name).execution_options(begin=begin)

    with engine.begin() as connection:
        found = {statement: connection.exec_driver_sql(statement).scalar_one() for statement in expected}

    assert found == expected


def parametrize_other_versions() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("change", "said"),
        [
            pytest.param(
                "UPDATE alembic_version SET version_num = '9999'",
                "Another version of Data Atlas wrote {database}. This version does not know its revision 9999.",
                id="newer",
            ),
            pytest.param(
                "UPDATE alembic_version SET version_num = '0002'",
                "Another version of Data Atlas wrote {database}. This version does not know its revision 0002.",
                id="older",
            ),
            pytest.param(
                "DROP TABLE alembic_version",
                "Another version of Data Atlas wrote {database}. It has no revision.",
                id="no-revision",
            ),
            pytest.param(
                "PRAGMA application_id = 0",
                "{database} does not have the application id of Data Atlas, which is 1145132108. "
                "It has no application id.",
                id="no-stamp",
            ),
        ],
    )


@parametrize_other_versions()
@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_the_export_refuses_a_database_of_another_version(tmp_path: Path, name: str, change: str, said: str) -> None:
    """
    Arrange: a database with a revision that this version does not have, without a revision or without a stamp.
    Act: run the export command on it.
    Assert: it fails and names the path, it writes no RDF, and the bytes of the file are the same.
    """
    database = tmp_path / name
    open_store(database)
    write_other_program(database, [change])
    before = database.read_bytes()

    done = run_export({"DATA_ATLAS_DATABASE": str(database)})

    assert (done.returncode, done.stdout) == (1, b"")
    assert said.format(database=database) in done.stderr.decode()
    assert database.read_bytes() == before


@parametrize_other_versions()
@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_a_tool_refuses_a_database_of_another_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, change: str, said: str
) -> None:
    """
    Arrange: a database with a revision that this version does not have, without a revision or without a stamp.
    Act: call a tool on it through the MCP server.
    Assert: the reply names the path and the reason, and the bytes of the file are the same.
    """
    database = tmp_path / name
    open_store(database)
    write_other_program(database, [change])
    before = database.read_bytes()
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))

    failed, _, message = call_tool("count_ranges", {})

    assert failed
    assert said.format(database=database) in message
    assert database.read_bytes() == before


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


def call_every_tool(database: Path, location: Path) -> None:
    leased = lease_next_range(database)
    items = [each.id for each in run_tool(database, mark, leased.range, ["text=ledger", "text=orders"]).result]
    run_tool(database, commit, leased.range)
    decisions: list[Decision] = [build_create(item, f"thing {item}", "a database table") for item in items]
    one, other = [each.entity for each in run_tool(database, resolve, leased.range, decisions).decided]
    run_tool(database, commit, leased.range)
    write_files(location, {"a.sql": "a new text", "new/d.sql": "a new file"})
    survey_location(database, str(location))
    run_tool(database, tag_inventory, str(location), [Tag(entry="a.sql", reason=Reason.SOURCE)])
    run_tool(database, lease_range)
    run_tool(database, count_ranges)
    run_tool(database, revise, [build_match(items[0], other)])
    run_tool(database, edit_entity, one, label="ledgers", description="a table", aliases=["books"])
    run_tool(database, merge_entities, [one, other])
    run_tool(database, get_entities, [one, other])
    run_tool(database, get_mentions, [one])
    for name in ("ledgers", "ledgre"):
        run_tool(database, search_entities, name)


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
    database, location = survey_files(tmp_path, contents)
    issued = list_statements(lambda: call_every_tool(database, location))
    recreate_indexes(database, order)

    assert [table for statement in issued for table in list_scanned(database, statement)] == read_whole
