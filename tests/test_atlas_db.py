import errno
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from time import monotonic

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import URL, create_engine, event, func, insert, select, text
from sqlalchemy.exc import DatabaseError, DBAPIError, IntegrityError, OperationalError
from sqlalchemy.pool import Pool

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.agent_sql import ColumnDescription
from agent_skills_mcp.atlas.db import AtlasDatabases, time_bound


def atlas_dir(tmp_path: Path) -> Path:
    """A name with a space and a number sign, which a database URI must escape."""
    path = tmp_path / "atlas #1"
    path.mkdir()
    return path


def test_fresh_database_matches_metadata(tmp_path: Path) -> None:
    """
    Arrange: an atlas directory without a work directory.
    Act: open its database.
    Assert: the schema at the head migration equals the metadata, the view exists, and git ignores the work directory.
    """
    root = atlas_dir(tmp_path)

    with AtlasDatabases() as databases, databases.open(root).writer.begin() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), orm.Base.metadata)
        view_rows = connection.execute(select(orm.rule_in_scope)).all()

    assert differences == []
    assert view_rows == []
    assert (root / ".work" / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert (root / ".work" / "atlas.sqlite").is_file()


def test_view_applies_scope_on_system_to_datasets_with_field(tmp_path: Path) -> None:
    """
    Arrange: a system with two datasets, one with a field 'deleted_at', and a rule scope on the system that names
    that field.
    Act: select from the view.
    Assert: the scope reaches only the dataset that has the field.
    """
    things = [
        ("system:crm", "system", None, "crm"),
        ("dataset:crm/customer", "dataset", "system:crm", "customer"),
        ("dataset:crm/region", "dataset", "system:crm", "region"),
        ("field:crm/customer/deleted_at", "field", "dataset:crm/customer", "Deleted_At"),
        ("field:crm/region/name", "field", "dataset:crm/region", "name"),
    ]

    with AtlasDatabases() as databases, databases.open(atlas_dir(tmp_path)).writer.begin() as connection:
        connection.execute(
            insert(orm.Claim),
            [
                {
                    "id": "c1",
                    "kind": "rule_scope",
                    "state": "unverified",
                    "producer_kind": "agent",
                    "producer_name": "extractor",
                    "evidence_kind": "report",
                    "recorded": "2026-12-01T09:00:00.000000+00:00",
                    "record": "{}",
                }
            ],
        )
        connection.execute(
            insert(orm.Thing),
            [
                {"key": key, "kind": kind, "container": container, "name": name, "claim": "c1"}
                for key, kind, container, name in things
            ],
        )
        connection.execute(
            insert(orm.RuleScope).values(
                claim="c1",
                rule="rule:crm/not_deleted",
                scope="system:crm",
                status="required",
                having_field="deleted_at",
            )
        )
        rows = connection.execute(select(orm.rule_in_scope.c.scope, orm.rule_in_scope.c.status)).all()

    assert [tuple(row) for row in rows] == [("dataset:crm/customer", "required")]


def test_writers_wait_for_each_other(tmp_path: Path) -> None:
    """
    Arrange: two registries on one atlas directory, as two server processes have, and a write transaction open on
    the first.
    Act: begin a write transaction on the second in a thread, then end the first.
    Assert: the second transaction starts only after the first ended, and a reader still reads while the first
    is open.
    """
    root = atlas_dir(tmp_path)
    recorded = "2026-12-01T09:00:00.000000+00:00"
    entered = threading.Event()

    with AtlasDatabases() as first, AtlasDatabases() as second:
        other = second.open(root)

        def write() -> None:
            with other.writer.begin() as connection:
                entered.set()
                connection.execute(insert(orm.Reading).values(document="b", revision="r1", recorded=recorded))

        with first.open(root).writer.begin() as connection:
            connection.execute(insert(orm.Reading).values(document="a", revision="r1", recorded=recorded))
            thread = threading.Thread(target=write)
            thread.start()
            entered_while_held = entered.wait(0.5)
            with other.reader.connect() as reader:
                read_while_held = reader.execute(select(func.count()).select_from(orm.Reading)).scalar_one()
        thread.join()
        with other.reader.connect() as reader:
            documents = reader.execute(select(orm.Reading.document).order_by(orm.Reading.document)).scalars()
            stored = list(documents)

    assert entered_while_held is False
    assert entered.is_set()
    assert read_while_held == 0
    assert stored == ["a", "b"]


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param(
            "insert into reading (document, revision, recorded) select document, revision, recorded from reading",
            id="insert",
        ),
        pytest.param("pragma query_only = off", id="pragma"),
        pytest.param("select count(*) from task", id="count of a ledger table"),
        pytest.param("select kind from task", id="column of a ledger table"),
        pytest.param("select version_num from alembic_version", id="migration version"),
        pytest.param("select name from sqlite_master", id="schema table"),
    ],
)
def test_reader_refuses_statements_other_than_reads_of_the_index(tmp_path: Path, sql: str) -> None:
    """
    Arrange: an opened atlas database.
    Act: send a write, a pragma, a read of a ledger table and a read of the schema table on the reader.
    Assert: the database refuses each of them.
    """
    with (
        AtlasDatabases() as databases,
        databases.open(atlas_dir(tmp_path)).reader.connect() as reader,
        pytest.raises(DatabaseError, match=r"not authorized|prohibited"),
    ):
        reader.execute(text(sql))


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param("attach :target as copy", id="attach"),
        pytest.param("vacuum into :target", id="vacuum into"),
    ],
)
def test_reader_creates_no_file(tmp_path: Path, sql: str) -> None:
    """
    Arrange: an opened atlas database, a path where no file exists, and a reader connection whose transaction a
    `commit` ended, because SQLite runs neither statement inside a transaction.
    Act: on that connection, attach a database at that path, or copy the database to it, with the path as a bound
    parameter.
    Assert: the authorizer refuses the statement, and no file exists at the path.
    """
    target = tmp_path / "copy.db"

    with AtlasDatabases() as databases, databases.open(atlas_dir(tmp_path)).reader.connect() as reader:
        reader.execute(text("commit"))
        with pytest.raises(DatabaseError, match=r"not authorized|authorization denied"):
            reader.execute(text(sql), {"target": str(target)})

    assert not target.exists()


def test_reader_refuses_a_value_longer_than_its_length_limit(tmp_path: Path) -> None:
    """
    Arrange: an opened atlas database.
    Act: build a blob of twenty million bytes on the writer and on the reader.
    Assert: the writer builds it, and the reader refuses it, so one function call of an agent's SQL cannot build a
    value of gigabytes.
    """
    sql = "select length(zeroblob(20000000))"

    with AtlasDatabases() as databases:
        database = databases.open(atlas_dir(tmp_path))
        with database.writer.begin() as writer:
            built = writer.execute(text(sql)).scalar_one()
        with database.reader.connect() as reader, pytest.raises(DBAPIError, match="too big"):
            reader.execute(text(sql)).scalar_one()

    assert built == 20_000_000


def test_file_system_without_hard_links_is_named(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Arrange: a file system that refuses each hard link, as some network and FAT file systems do.
    Act: open a new atlas.
    Assert: the error says that the atlas directory needs a file system with hard links, and no draft is left.
    """
    root = atlas_dir(tmp_path)

    def refuse_link(self: Path, target: Path) -> None:
        raise PermissionError(errno.EPERM, "Operation not permitted", str(self), str(target))

    monkeypatch.setattr(Path, "hardlink_to", refuse_link)

    with AtlasDatabases() as databases, pytest.raises(PermissionError, match="needs a file system with hard links"):
        databases.open(root)

    assert sorted(path.name for path in (root / ".work").iterdir()) == [".gitignore"]


def test_open_removes_drafts_that_a_crash_left(tmp_path: Path) -> None:
    """
    Arrange: a work directory with a draft database and its WAL file, as a crash leaves them, and another file
    whose name starts with the database's name.
    Act: open the atlas.
    Assert: the draft and its WAL file are gone, and the other file stays.
    """
    root = atlas_dir(tmp_path)
    work = root / ".work"
    work.mkdir()
    draft = f"atlas.sqlite.{'0123456789abcdef' * 2}"
    for name in (draft, f"{draft}-wal", "atlas.sqlite.notes"):
        (work / name).write_bytes(b"left")

    with AtlasDatabases() as databases:
        databases.open(root)

    assert sorted(path.name for path in work.iterdir()) == [".gitignore", "atlas.sqlite", "atlas.sqlite.notes"]


def test_reader_runs_a_recursive_query_with_a_join_and_an_aggregate(tmp_path: Path) -> None:
    """
    Arrange: an atlas database with two readings of one document.
    Act: on the reader, join the readings to a recursive common table expression of three numbers and count them.
    Assert: the count is the product of the two row counts.
    """
    sql = """
        with recursive n (x) as (select 1 union all select x + 1 from n where x < 3)
        select count(*) from n join reading on reading.document = :document
    """
    root = atlas_dir(tmp_path)
    recorded = "2026-12-01T09:00:00.000000+00:00"

    with AtlasDatabases() as databases:
        database = databases.open(root)
        with database.writer.begin() as connection:
            connection.execute(
                insert(orm.Reading),
                [{"document": "a", "revision": revision, "recorded": recorded} for revision in ("r1", "r2")],
            )
        with database.reader.connect() as reader:
            count = reader.execute(text(sql), {"document": "a"}).scalar_one()

    assert count == 6


def test_statement_that_runs_past_the_bound_is_interrupted(tmp_path: Path) -> None:
    """
    Arrange: an opened atlas database, and a bound of a tenth of a second.
    Act: count the rows of a recursive common table expression that never ends, on the reader.
    Assert: the database interrupts the statement, which raises a timeout soon after the bound.
    """
    sql = "with recursive c (x) as (select 1 union all select x + 1 from c) select count(*) from c"

    with AtlasDatabases() as databases, databases.open(atlas_dir(tmp_path)).reader.connect() as reader:
        started = monotonic()
        with pytest.raises(TimeoutError), time_bound(reader, timedelta(milliseconds=100)):
            reader.execute(text(sql)).scalar_one()
        elapsed = monotonic() - started

    assert elapsed < 5


def test_failed_migration_disposes_its_engine(tmp_path: Path) -> None:
    """
    Arrange: an atlas database file that holds a table of the first migration but no migration version.
    Act: open the atlas.
    Assert: the migration fails, and every connection that the engine opened is closed again.
    """
    root = atlas_dir(tmp_path)
    work = root / ".work"
    work.mkdir()
    with AtlasDatabases() as databases:
        engine = create_engine(URL.create("sqlite", database=str(work / "atlas.sqlite")))
        with engine.begin() as connection:
            connection.execute(text("create table claim (id text)"))
        engine.dispose()
        opened: list[object] = []
        closed: list[object] = []

        def on_connect(dbapi_connection: object, record: object) -> None:
            opened.append(dbapi_connection)

        def on_close(dbapi_connection: object, record: object) -> None:
            closed.append(dbapi_connection)

        event.listen(Pool, "connect", on_connect)
        event.listen(Pool, "close", on_close)
        try:
            with pytest.raises(OperationalError, match="already exists"):
                databases.open(root)
        finally:
            event.remove(Pool, "connect", on_connect)
            event.remove(Pool, "close", on_close)

    assert opened
    assert closed == opened


def test_processes_that_open_a_new_atlas_together_all_open_it(tmp_path: Path) -> None:
    """
    Arrange: ten new atlas directories.
    Act: open each from four registries at the same moment, as four server processes do.
    Assert: every open succeeds, and each database is in WAL mode.
    """
    roots = [tmp_path / f"atlas-{number}" for number in range(10)]
    for root in roots:
        root.mkdir()

    def open_together(root: Path) -> list[str]:
        start = threading.Barrier(4)

        def open_once(position: int) -> str:
            start.wait()
            with AtlasDatabases() as databases, databases.open(root).writer.begin() as connection:
                return connection.execute(text("pragma journal_mode")).scalar_one()

        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(open_once, range(4)))

    modes = [mode for root in roots for mode in open_together(root)]

    assert modes == ["wal"] * 40


def test_registry_opens_each_directory_once(tmp_path: Path) -> None:
    """
    Arrange: one registry.
    Act: open the same atlas directory under two spellings of its path.
    Assert: both give the same database, which stands at the head migration.
    """
    root = atlas_dir(tmp_path)

    with AtlasDatabases() as databases:
        first = databases.open(root)
        again = databases.open(root / ".work" / "..")
        with again.writer.begin() as connection:
            version = connection.execute(text("select version_num from alembic_version")).scalar_one()

    assert again is first
    assert version == "0001"


def test_second_process_reads_ledger_rows(tmp_path: Path) -> None:
    """
    Arrange: a task with its unit lines and no problems, written through one registry.
    Act: read it through a second registry on the same directory.
    Assert: the lines come back as a list, the missing problems are SQL null, and a lease gets the next id.
    """
    root = atlas_dir(tmp_path)

    with AtlasDatabases() as first, AtlasDatabases() as second:
        with first.open(root).writer.begin() as connection:
            task_id = connection.execute(
                insert(orm.Task)
                .values(
                    kind="extract",
                    document="codebase:dw/jobs/load.sql",
                    revision="r1",
                    first_line=1,
                    last_line=2,
                    lines=["select 1", "from dual"],
                    about="codebase:dw",
                    state="pending",
                    problems=None,
                )
                .returning(orm.Task.id)
            ).scalar_one()
            lease_id = connection.execute(insert(orm.Lease).values(task=task_id).returning(orm.Lease.id)).scalar_one()
        with second.open(root).writer.begin() as connection:
            lines, attempts = connection.execute(select(orm.Task.lines, orm.Task.attempts)).one()
            without_problems = connection.execute(
                select(func.count()).select_from(orm.Task).where(orm.Task.problems.is_(None))
            ).scalar_one()

    assert (task_id, lease_id) == (1, 1)
    assert (lines, attempts) == (["select 1", "from dual"], 0)
    assert without_problems == 1


def test_derived_tables_hold_index_and_offsets() -> None:
    """
    Arrange: the metadata.
    Act: list the derived tables.
    Assert: they hold the index and the offsets but not the ledger, and claim comes before the tables that
    refer to it.
    """
    names = [table.name for table in orm.derived_tables()]

    assert {"claim", "mention", "verdict", "thing", "rule_scope", "source_file"} <= set(names)
    assert {"task", "lease", "source_match"}.isdisjoint(names)
    assert names.index("claim") < names.index("mention")


def test_describe_tables_gives_comments() -> None:
    """
    Arrange: the view.
    Act: describe it.
    Assert: the description holds the table comment and each column with its comment.
    """
    (described,) = orm.describe_tables([orm.rule_in_scope])

    assert described.name == "rule_in_scope"
    assert described.comment is not None
    assert described.comment.startswith("Each scope of a rule")
    assert [column.name for column in described.columns] == ["claim", "rule", "scope", "status"]
    assert described.columns[3] == ColumnDescription(name="status", comment="'required' or 'holds'.")


def test_writer_connections_check_foreign_keys_and_wait_for_the_lock(tmp_path: Path) -> None:
    """
    Arrange: an opened atlas database, and two writer connections open at the same time, so that the pool gives
    each its own driver connection.
    Act: on each in turn, read the pragmas and insert a lease of a task that does not exist, then roll back.
    Assert: each driver connection checks foreign keys, syncs at the normal level and waits five minutes for the
    lock, and each refuses the lease.
    """
    pragmas = text("select * from pragma_foreign_keys, pragma_synchronous, pragma_busy_timeout")
    read: list[tuple[object, ...]] = []
    refused: list[str] = []

    with AtlasDatabases() as databases:
        writer = databases.open(atlas_dir(tmp_path)).writer
        with writer.connect() as first, writer.connect() as second:
            drivers = {id(first.connection.driver_connection), id(second.connection.driver_connection)}
            for connection in (first, second):
                read.append(tuple(connection.execute(pragmas).one()))
                try:
                    connection.execute(insert(orm.Lease).values(task=99))
                except IntegrityError as error:
                    refused.append(str(error.orig))
                connection.rollback()

    assert len(drivers) == 2
    assert read == [(1, 1, 300_000)] * 2
    assert refused == ["FOREIGN KEY constraint failed"] * 2
