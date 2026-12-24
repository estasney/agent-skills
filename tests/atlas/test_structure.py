import sqlite3
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from itertools import permutations
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import Select
from sqlalchemy.dialects import sqlite

from agent_skills_mcp.atlas.db import build_engine, build_migration_config, open_migration, upgrade_tables
from agent_skills_mcp.atlas.entities import build_name_owners_select
from agent_skills_mcp.atlas.ids import list_entities
from agent_skills_mcp.atlas.ownership import ForeignDatabase, get_application_id
from agent_skills_mcp.atlas.places import build_inventoried_select
from agent_skills_mcp.atlas.queries.files import build_current_files_select
from agent_skills_mcp.atlas.queries.folders import build_files_select
from agent_skills_mcp.atlas.queries.trigrams import build_similar_select
from agent_skills_mcp.atlas.vocabulary import Start

from .ranges import fill_database
from .reads import select_changes
from .tools import call_store, call_tool, open_store, run_export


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
    Assert: no opener is refused, and each path holds one stamped store with the starting entities once.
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
    assert {len(call_store(open_store(tmp_path / f"{index}.sqlite3"), select_changes)) for index in range(paths)} == {
        len(Start)
    }


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize("statements", [pytest.param([], id="empty file"), pytest.param(["VACUUM"], id="no tables")])
def test_empty_database_becomes_a_store(tmp_path: Path, name: str, statements: list[str]) -> None:
    """
    Arrange: a SQLite file with no tables and no application id.
    Act: open it as a store.
    Assert: the store is created in it, with the starting entities and the Data Atlas application id.
    """
    path = tmp_path / name
    write_other_program(path, statements)

    store = open_store(path)

    assert call_store(store, list_entities) == [start.value for start in Start]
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
@pytest.mark.parametrize("prefixes", [("sqlite_", "term_words", "term_grams")])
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
        pytest.param("UPDATE stage_commit SET stage = 'other'", id="stage"),
        pytest.param("UPDATE listed_text SET text = 2", id="text"),
        pytest.param("UPDATE change SET seq = 9", id="change"),
        pytest.param("DELETE FROM change", id="change-removed"),
        pytest.param("UPDATE reference SET material = 'x'", id="reference"),
        pytest.param("DELETE FROM reference", id="reference-removed"),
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
            "change",
            "reference",
            "listed_text",
            "chunk",
            "lease",
            "stage_commit",
            "annotation",
            "item",
            "mention",
            "current",
            "current_reference",
            "label",
            "entity_mention",
            "latest_listing",
        ):
            connection.execute(f"INSERT OR IGNORE INTO {table} SELECT * FROM filled.{table}")


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize(
    ("add", "remove"),
    [
        pytest.param(
            "INSERT INTO change (entity, seq, agent, at, body) VALUES ('P1', 99, '', '', '') RETURNING number",
            "DROP TRIGGER change_never_removed; DELETE FROM change WHERE number = ?",
            id="change",
        ),
        pytest.param(
            "INSERT INTO lease (chunk, held_until) VALUES (1, 0) RETURNING id",
            "DELETE FROM lease WHERE id = ?",
            id="lease",
        ),
        pytest.param(
            "INSERT INTO item (range, name) VALUES (1, 'other') RETURNING id",
            "DELETE FROM item WHERE id = ?",
            id="item",
        ),
    ],
)
@parametrize_authors()
def test_the_number_of_a_removed_last_row_is_not_given_again(
    tmp_path: Path, create: Callable[[Path], None], name: str, add: str, remove: str
) -> None:
    """
    Arrange: a new database, and a last row that is added and then removed.
    Act: add the row again.
    Assert: it has a higher number.
    """
    copy_filled_rows(tmp_path, tmp_path / name, create)
    [(first,)] = read_rows(tmp_path / name, add)
    *earlier, last = remove.split("; ")
    for statement in earlier:
        read_rows(tmp_path / name, statement)
    read_rows(tmp_path / name, last, first)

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
        pytest.param("UPDATE label SET entity = 'Q999' WHERE entity = 'Q3'", id="entity"),
        pytest.param("UPDATE current_reference SET reference = 'R999'", id="reference"),
        pytest.param("UPDATE chunk SET version = 'other'", id="file-version"),
        pytest.param("UPDATE item SET range = 999", id="range"),
        pytest.param("UPDATE entity_mention SET annotation = 999 WHERE annotation = 1", id="annotation"),
        pytest.param("DELETE FROM current", id="statement-with-references"),
        pytest.param("INSERT INTO unopened VALUES ('file:///x', 'closed')", id="location"),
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
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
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

    failed, _, message = call_tool("status", {})

    assert failed
    assert said.format(database=database) in message
    assert database.read_bytes() == before


def recreate_indexes(database: Path, names: Sequence[str]) -> None:
    with closing(sqlite3.connect(database)) as connection:
        written = {
            name: connection.execute("SELECT sql FROM sqlite_master WHERE name = ?", (name,)).fetchone()[0]
            for name in names
        }
        for name in names:
            connection.execute(f"DROP INDEX {name}")
        for name in names:
            connection.execute(written[name])


@pytest.mark.parametrize(
    ("select", "expected"),
    [
        pytest.param(
            build_files_select("Q3"),
            [
                "SCAN parent",
                "SEARCH current USING INDEX current_value (property=? AND value_type=? AND value=?)",
                "SCAN below",
                "SEARCH current USING INDEX current_subject (subject=? AND property=?)",
                "SEARCH label USING INDEX sqlite_autoindex_label_1 (entity=?) LEFT-JOIN",
                "SEARCH current_1 USING INDEX current_subject (subject=? AND property=?)",
            ],
            id="files-below-a-folder",
        ),
        pytest.param(
            build_current_files_select(),
            [
                "SEARCH current_1 USING INDEX current_value (property=? AND value_type=? AND value=?)",
                "SEARCH current_2 USING INDEX current_subject (subject=? AND property=?)",
                "SEARCH label USING INDEX sqlite_autoindex_label_1 (entity=?) LEFT-JOIN",
                "SEARCH listed_text USING INDEX sqlite_autoindex_listed_text_1 (file=? AND version=?) LEFT-JOIN",
            ],
            id="current-files",
        ),
        pytest.param(
            build_similar_select({"led", "edg"}, 0.3),
            [
                "SEARCH trigram USING PRIMARY KEY (gram=?)",
                "SCAN near",
                "SEARCH trigram_name USING INTEGER PRIMARY KEY (rowid=?)",
            ],
            id="similar-names",
        ),
        pytest.param(
            build_name_owners_select().params(labels="[]", descriptions="[]"),
            [
                "SEARCH term_name USING COVERING INDEX sqlite_autoindex_term_name_1 (key=?)",
                "SEARCH label USING INDEX sqlite_autoindex_label_1 (entity=?)",
                "SEARCH description USING INDEX sqlite_autoindex_description_1 (entity=?)",
                "SEARCH current USING INDEX current_subject (subject=? AND property=?)",
            ],
            id="owners-of-names",
        ),
        pytest.param(
            build_inventoried_select().params(paths="[]"),
            ["SCAN label", "SEARCH current USING INDEX current_subject (subject=? AND property=?)"],
            id="known-paths",
        ),
    ],
)
@pytest.mark.parametrize("indexes", list(permutations(["current_subject", "current_value"])), ids="-first-".join)
@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_the_long_selects_use_the_indexes(
    tmp_path: Path, name: str, indexes: tuple[str, str], select: Select[str, str], expected: list[str]
) -> None:
    """
    Arrange: a new database whose two indexes on the statements were made in one order or the other.
    Act: ask SQLite how it runs the walk through folders, the list of files, the search for similar names,
    the owners of names and the known paths, with bound values.
    Assert: each step that reads a stored table uses its index, in the order that was measured to be fast.
    """
    open_store(tmp_path / name)
    recreate_indexes(tmp_path / name, indexes)
    sent = select.compile(dialect=sqlite.dialect()).construct_expanded_state()

    plan = [
        str(detail).replace("EXISTS USING", "USING")
        for *_, detail in read_rows(
            tmp_path / name, f"EXPLAIN QUERY PLAN {sent.statement}", *(sent.positional_parameters or ())
        )
    ]

    assert [step for step in plan if step in expected] == expected
