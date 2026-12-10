import errno
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import URL, create_engine, event, func, insert, select, text
from sqlalchemy.exc import DatabaseError, DBAPIError, IntegrityError, OperationalError
from sqlalchemy.pool import Pool

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.agent_sql import ColumnDescription
from agent_skills_mcp.atlas.claims import Agent, Claim, Passage, Person, Report
from agent_skills_mcp.atlas.db import migration_config, time_bound
from agent_skills_mcp.atlas.index import add_records, read_merges
from agent_skills_mcp.atlas.projects import Project, default_glossary_claim
from tests.atlas_db import Atlases
from tests.atlas_payloads import Payload, concept, dataset, field, parse, system


def atlas_dir(tmp_path: Path) -> Path:
    """A name with a space and a number sign, which a database URI must escape."""
    path = tmp_path / "atlas #1"
    path.mkdir()
    return path


def test_fresh_database_matches_metadata(tmp_path: Path) -> None:
    """
    Arrange: an atlas directory without a work directory.
    Act: open its database.
    Assert: the schema at the head migration equals the metadata, and the view exists.
    """
    root = atlas_dir(tmp_path)

    with Atlases() as databases, databases.open(root).writer.begin() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), orm.Base.metadata)
        view_rows = connection.execute(select(orm.rule_in_scope)).all()

    assert differences == []
    assert view_rows == []
    assert (root / "atlas.sqlite").is_file()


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

    with Atlases() as databases, databases.open_with_project(atlas_dir(tmp_path)).writer.begin() as connection:
        connection.execute(
            insert(orm.Claim),
            [
                {
                    "id": "c1",
                    "project": "shop-0000",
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
    entered = threading.Event()

    with Atlases() as first, Atlases() as second:
        other = second.open(root)

        def write() -> None:
            with other.writer.begin() as connection:
                entered.set()
                connection.execute(
                    insert(orm.Document).values(
                        document="b", revision="r1", text="", about="x", reader="agent", kind="code"
                    )
                )

        with first.open(root).writer.begin() as connection:
            connection.execute(
                insert(orm.Document).values(
                    document="a", revision="r1", text="", about="x", reader="agent", kind="code"
                )
            )
            thread = threading.Thread(target=write)
            thread.start()
            entered_while_held = entered.wait(0.5)
            with other.reader.connect() as reader:
                read_while_held = reader.execute(select(func.count()).select_from(orm.Document)).scalar_one()
        thread.join()
        with other.reader.connect() as reader:
            documents = reader.execute(select(orm.Document.document).order_by(orm.Document.document)).scalars()
            stored = list(documents)

    assert entered_while_held is False
    assert entered.is_set()
    assert read_while_held == 0
    assert stored == ["a", "b"]


@pytest.mark.parametrize(
    "sql",
    [
        pytest.param(
            "insert into document (document, revision, text) select document, revision, text from document",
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
        Atlases() as databases,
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

    with Atlases() as databases, databases.open(atlas_dir(tmp_path)).reader.connect() as reader:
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

    with Atlases() as databases:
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
    Assert: the error says that the data directory needs a file system with hard links, and no draft is left.
    """
    root = atlas_dir(tmp_path)

    def refuse_link(self: Path, target: Path) -> None:
        raise PermissionError(errno.EPERM, "Operation not permitted", str(self), str(target))

    monkeypatch.setattr(Path, "hardlink_to", refuse_link)

    with Atlases() as databases, pytest.raises(PermissionError, match="needs a file system with hard links"):
        databases.open(root)

    assert sorted(path.name for path in root.iterdir()) == []


def test_open_removes_drafts_that_a_crash_left(tmp_path: Path) -> None:
    """
    Arrange: a directory with a draft database and its WAL file, as a crash leaves them, and another file
    whose name starts with the database's name.
    Act: open the atlas.
    Assert: the draft and its WAL file are gone, and the other file stays.
    """
    work = atlas_dir(tmp_path)
    draft = f"atlas.sqlite.{'0123456789abcdef' * 2}"
    for name in (draft, f"{draft}-wal", "atlas.sqlite.notes"):
        (work / name).write_bytes(b"left")

    with Atlases() as databases:
        databases.open(work)

    assert sorted(path.name for path in work.iterdir()) == ["atlas.sqlite", "atlas.sqlite.notes"]


def test_reader_runs_a_recursive_query_with_a_join_and_an_aggregate(tmp_path: Path) -> None:
    """
    Arrange: an atlas database with two revisions of one document.
    Act: on the reader, join the revisions to a recursive common table expression of three numbers and count them.
    Assert: the count is the product of the two row counts.
    """
    sql = """
        with recursive n (x) as (select 1 union all select x + 1 from n where x < 3)
        select count(*) from n join document on document.document = :document
    """
    root = atlas_dir(tmp_path)

    with Atlases() as databases:
        database = databases.open(root)
        with database.writer.begin() as connection:
            connection.execute(
                insert(orm.Document),
                [
                    {"document": "a", "revision": revision, "text": "", "about": "a", "reader": "agent", "kind": "code"}
                    for revision in ("r1", "r2")
                ],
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

    with Atlases() as databases, databases.open(atlas_dir(tmp_path)).reader.connect() as reader:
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
    with Atlases() as databases:
        engine = create_engine(URL.create("sqlite", database=str(root / "atlas.sqlite")))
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
            with Atlases() as databases, databases.open(root).writer.begin() as connection:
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

    with Atlases() as databases:
        first = databases.open(root)
        again = databases.open(root / "sub" / "..")
        with again.writer.begin() as connection:
            version = connection.execute(text("select version_num from alembic_version")).scalar_one()

    assert again is first
    assert version == "0024"


def test_second_process_reads_ledger_rows(tmp_path: Path) -> None:
    """
    Arrange: a task with no problems, written through one registry.
    Act: read it through a second registry on the same directory.
    Assert: the missing problems are SQL null, and a lease gets the next id.
    """
    root = atlas_dir(tmp_path)

    with Atlases() as first, Atlases() as second:
        with first.open(root).writer.begin() as connection:
            connection.execute(
                insert(orm.Document).values(
                    document="codebase:dw/jobs/load.sql",
                    revision="r1",
                    text="",
                    about="x",
                    reader="agent",
                    kind="code",
                )
            )
            task_id = connection.execute(
                insert(orm.Task)
                .values(
                    kind="extract",
                    document="codebase:dw/jobs/load.sql",
                    revision="r1",
                    first_line=1,
                    last_line=2,
                    batch="jobs",
                    position=1,
                    state="pending",
                    problems=None,
                )
                .returning(orm.Task.id)
            ).scalar_one()
            lease_id = connection.execute(insert(orm.Lease).values(task=task_id).returning(orm.Lease.id)).scalar_one()
        with second.open(root).writer.begin() as connection:
            attempts = connection.execute(select(orm.Task.attempts)).scalar_one()
            without_problems = connection.execute(
                select(func.count()).select_from(orm.Task).where(orm.Task.problems.is_(None))
            ).scalar_one()

    assert (task_id, lease_id) == (1, 1)
    assert attempts == 0
    assert without_problems == 1


def test_readable_tables_hold_records_and_index() -> None:
    """
    Arrange: the metadata.
    Act: list the readable tables.
    Assert: they hold the records and the index but not the ledger, and claim comes before the tables that
    refer to it.
    """
    names = [table.name for table in orm.readable_tables()]

    assert {"project", "document", "claim", "mention", "verdict", "thing", "rule_scope"} <= set(names)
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

    with Atlases() as databases:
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


def store_at(path: Path, revision: str, projects: list[Project], claims: dict[str, list[Claim]]) -> None:
    """A store at an earlier revision, with the projects and the claims of each."""
    engine = create_engine(f"sqlite:///{path}")
    config = migration_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, revision)
        for project in projects:
            connection.execute(text("insert into project (id, origin) values (:id, :origin)"), vars(project))
            add_records(connection, project.id, claims.get(project.id, []))
    engine.dispose()


def dump(path: Path) -> list[str]:
    """Every table and row of the store, as SQL."""
    with sqlite3.connect(path) as connection:
        return list(connection.iterdump())


def rows_by_table(path: Path) -> dict[str, list[tuple[object, ...]]]:
    """Every row of each table of the store, in row order."""
    with sqlite3.connect(path) as connection:
        tables = [
            name for (name,) in connection.execute("select name from sqlite_master where type = 'table' order by name")
        ]
        return {
            table: [tuple(row) for row in connection.execute(f'select * from "{table}" order by rowid')]
            for table in tables
        }


def test_migration_gives_each_project_of_an_older_store_its_default_glossary(tmp_path: Path) -> None:
    """
    Arrange: a store at the revision before glossaries, with a project that holds a concept and a relation of the
    earlier kind narrower_than, a project with one earlier claim, and a project without claims; and a copy of it.
    Act: open the store and the copy, which migrates each to the head.
    Assert: each project names its default glossary, declared by the claim that the script that adds a project
    writes, at the time of the latest claim of the project, else of the store. The earlier claims, their states,
    their stored records and their index rows stay. Both migrations give equal stores.
    """
    first, second = atlas_dir(tmp_path), tmp_path / "copy"
    second.mkdir()
    shop = Project(id="Shop_Repo-0000", origin="example.com/acme/shop")
    billing = Project(id="billing-0000", origin="example.com/acme/billing")
    empty = Project(id="empty-0000", origin="example.com/acme/empty")
    recorded = datetime(2026, 12, 1, tzinfo=UTC)
    report = Report(kind="report", origin="user", content="The user said so.")
    person = Person(kind="person", name="ann")
    concepts = [
        Claim.record(parse({"kind": "concept", "ref": concept(name), "definition": "Words."}), report, person, recorded)
        for name in ("customer", "party")
    ]
    relation = Claim.record(
        parse(
            {
                "kind": "concept_relation",
                "subject": concept("customer"),
                "relation": "narrower_than",
                "other": concept("party"),
            }
        ),
        report,
        person,
        recorded,
    )
    invoice = Claim.record(
        parse({"kind": "concept", "ref": concept("invoice"), "definition": "A bill."}),
        report,
        person,
        recorded - timedelta(days=1),
    )
    earlier = [*concepts, relation, invoice]
    store_at(
        first / "atlas.sqlite",
        "0011",
        [shop, billing, empty],
        {shop.id: [*concepts, relation], billing.id: [invoice]},
    )
    (second / "atlas.sqlite").write_bytes((first / "atlas.sqlite").read_bytes())
    with sqlite3.connect(first / "atlas.sqlite") as connection:
        relation_before = connection.execute("select id, record from claim where kind = 'concept_relation'").fetchone()

    with Atlases() as databases, databases.open(first).reader.connect() as connection:
        defaults = dict(connection.execute(select(orm.DefaultGlossary.project, orm.DefaultGlossary.glossary)).all())
        claims = dict(connection.execute(select(orm.Claim.id, orm.Claim.state)).all())
        things = dict(connection.execute(select(orm.Thing.key, orm.Thing.kind)).all())
        named = sorted(
            (glossary, name) for glossary, name in connection.execute(select(orm.Glossary.glossary, orm.Glossary.name))
        )
        relations = connection.execute(select(orm.ConceptRelation.relation)).scalars().all()
        stored = {
            claim.id: claim
            for claim in (
                Claim.model_validate_json(record)
                for record in connection.scalars(select(orm.Claim.record).where(orm.Claim.kind == "glossary"))
            )
        }
        relation_after = connection.execute(
            select(orm.Claim.id, orm.Claim.record).where(orm.Claim.kind == "concept_relation")
        ).one()
    with Atlases() as databases:
        databases.open(second)

    expected = {
        project.id: default_glossary_claim(project, at)
        for project, at in [(shop, recorded), (billing, recorded - timedelta(days=1)), (empty, recorded)]
    }
    assert defaults == {
        shop.id: "glossary:shop-repo-0000",
        billing.id: "glossary:billing-0000",
        empty.id: "glossary:empty-0000",
    }
    assert stored == {claim.id: claim for claim in expected.values()}
    assert claims == {
        **{claim.id: "unverified" for claim in earlier},
        **{claim.id: "unverified" for claim in expected.values()},
    }
    assert things == {
        "concept:customer": "concept",
        "concept:party": "concept",
        "concept:invoice": "concept",
        **dict.fromkeys(defaults.values(), "glossary"),
    }
    assert named == sorted((defaults[project], project) for project in defaults)
    assert relations == ["narrower_than"]
    assert tuple(relation_after) == relation_before
    assert relation_after.id == relation.id
    assert json.loads(relation_after.record)["statement"]["relation"] == "narrower_than"
    assert dump(first / "atlas.sqlite") == dump(second / "atlas.sqlite")


def test_migration_of_a_store_without_claims_gives_the_default_glossary_the_time_of_the_revision(
    tmp_path: Path,
) -> None:
    """
    Arrange: a store at the revision before glossaries, with one project and no claim.
    Act: open the store, which migrates it to the head.
    Assert: the declaration of the default glossary has the creation time of the revision.
    """
    root = atlas_dir(tmp_path)
    project = Project(id="shop-0000", origin="example.com/acme/shop")
    store_at(root / "atlas.sqlite", "0011", [project], {})

    with Atlases() as databases, databases.open(root).reader.connect() as connection:
        stored = Claim.model_validate_json(connection.scalars(select(orm.Claim.record)).one())

    assert stored == default_glossary_claim(project, datetime(2026, 12, 8, 9, tzinfo=UTC))


def test_migration_to_keys_and_classifications_keeps_every_row_of_a_populated_store(tmp_path: Path) -> None:
    """
    Arrange: a store at the revision before system kinds, owners, keys and classifications, with a system, two
    tables, their fields and a join that a catalog import stated from a foreign key; and a copy of it.
    Act: open the store and the copy, which migrates each to the head.
    Assert: every row of the earlier store stays, apart from the tables that a later migration gives new columns,
    the new tables are empty but the table of earlier keys, which holds each key of a kind that holds a bare name,
    and both migrations give equal stores.
    """
    first, second = atlas_dir(tmp_path), tmp_path / "copy"
    second.mkdir()
    shop = Project(id="shop-0000", origin="example.com/acme/shop")
    report = Report(kind="report", origin="user", content="The user said so.")
    person = Person(kind="person", name="ann")
    payloads: list[Payload] = [
        {"kind": "system", "ref": system("crm")},
        {"kind": "dataset", "ref": dataset("crm", "public", "customer")},
        {"kind": "field", "ref": field("crm", "public", "customer", "id")},
        {"kind": "dataset", "ref": dataset("crm", "public", "orders")},
        {"kind": "field", "ref": field("crm", "public", "orders", "customer_id")},
        {
            "kind": "relationship",
            "left": [field("crm", "public", "orders", "customer_id")],
            "right": [field("crm", "public", "customer", "id")],
            "cardinality": "many_to_one",
        },
    ]
    claims = [Claim.record(parse(payload), report, person, datetime(2026, 12, 1, tzinfo=UTC)) for payload in payloads]
    store_at(first / "atlas.sqlite", "0012", [shop], {shop.id: claims})
    (second / "atlas.sqlite").write_bytes((first / "atlas.sqlite").read_bytes())
    before = rows_by_table(first / "atlas.sqlite")

    with Atlases() as databases:
        databases.open(first)
        databases.open(second)
    after = rows_by_table(first / "atlas.sqlite")

    added = {
        orm.SystemKind.__tablename__,
        orm.Owner.__tablename__,
        orm.PrimaryKey.__tablename__,
        orm.ForeignKeyPair.__tablename__,
        orm.DatasetIndex.__tablename__,
        orm.Classification.__tablename__,
        orm.ClassificationAssignment.__tablename__,
        orm.Coverage.__tablename__,
        orm.Person.__tablename__,
        orm.PersonRole.__tablename__,
        orm.Authority.__tablename__,
        orm.Speaker.__tablename__,
        orm.OpenField.__tablename__,
        orm.OpenRelation.__tablename__,
        orm.RestsOn.__tablename__,
        orm.InferenceMark.__tablename__,
        orm.InferredIn.__tablename__,
    }
    given_columns_later = {
        orm.Document.__tablename__,
        orm.Reading.__tablename__,
        orm.Tracked.__tablename__,
        orm.Task.__tablename__,
    }
    kept = set(before) - {"alembic_version"} - given_columns_later
    assert {table: after[table] for table in kept} == {table: before[table] for table in kept}
    assert set(after) - set(before) == {
        *added,
        orm.EarlierKey.__tablename__,
        orm.SchemaDescription.__tablename__,
        orm.SameAs.__tablename__,
        orm.Build.__tablename__,
    }
    assert not [row for table in added for row in after[table]]
    assert sorted(after[orm.EarlierKey.__tablename__]) == sorted(
        (key,) for key, kind, *_ in after[orm.Thing.__tablename__] if kind in bare_name_kinds()
    )
    assert dump(first / "atlas.sqlite") == dump(second / "atlas.sqlite")


def bare_name_kinds() -> set[str]:
    """The kinds whose key holds a bare name."""
    return {"system", "codebase", "concept", "rule", "glossary", "category", "classification"}


def created_by_orm(path: Path) -> Path:
    """A store that the metadata of `orm.py` creates, without a migration."""
    engine = create_engine(f"sqlite:///{path}")
    orm.Base.metadata.create_all(engine)
    engine.dispose()
    return path


def column_shapes(path: Path) -> dict[str, set[tuple[object, ...]]]:
    """
    The columns of the tables that the migration to source kinds builds again, each with its type, not null,
    default and primary key position.
    """
    with sqlite3.connect(path) as connection:
        return {
            table: {tuple(row[1:]) for row in connection.execute(f"pragma table_info('{table}')")}
            for table in ("document", "reading")
        }


def test_migration_to_source_kinds_records_the_kind_and_readers_that_the_store_implied(tmp_path: Path) -> None:
    """
    Arrange: a store at the revision before source kinds, with a rows file that a script read, a view definition,
    a rendering, a markdown file and a code file, a reading of each, a claim that cites the markdown file, a
    tracked repo and a tracked system; and a copy of it.
    Act: open the store and the copy, which migrates each to the head.
    Assert: each document revision has the kind that the export derived before, each reading has version 1 of
    the reader of its revision, each tracked thing has its kind, the coverage is empty, every other row stays,
    and both migrations give equal stores.
    """
    first, second = atlas_dir(tmp_path), tmp_path / "copy"
    second.mkdir()
    shop = Project(id="shop-0000", origin="example.com/acme/shop")
    claim = Claim.record(
        parse({"kind": "concept", "ref": concept("churn"), "definition": "A lost customer."}),
        Passage(
            kind="passage",
            document="codebase:shop/docs/terms.MD",
            revision="r1",
            first_line=1,
            last_line=1,
            quote="Churn",
        ),
        Agent(kind="agent", name="atlas-extractor", model="small"),
        datetime(2026, 12, 1, tzinfo=UTC),
    )
    documents = [
        ("catalog/shop/rows.jsonl", "script", "system:shop"),
        ("catalog/shop/definitions/dataset/crm/v.sql", "agent", "dataset:shop/crm/v"),
        ("dataset:shop/crm/customer", "agent", "dataset:shop/crm/customer"),
        ("codebase:shop/docs/terms.MD", "agent", "codebase:shop"),
        ("codebase:shop/etl/load.py", "agent", "codebase:shop"),
    ]
    store_at(first / "atlas.sqlite", "0013", [shop], {})
    with sqlite3.connect(first / "atlas.sqlite") as connection:
        for document, reader, about in documents:
            connection.execute(
                "insert into document (document, revision, text, about, reader) values (?, 'r1', 'Churn', ?, ?)",
                (document, about, reader),
            )
            connection.execute(
                "insert into reading (document, revision, recorded, project, producer_name) "
                "values (?, 'r1', '2026-12-01T00:00:00.000000+00:00', ?, 'add-sources')",
                (document, shop.id),
            )
        for key in ("codebase:shop", "system:shop"):
            connection.execute(
                "insert into tracked (project, key, added) values (?, ?, '2026-12-01T00:00:00.000000+00:00')",
                (shop.id, key),
            )
    engine = create_engine(f"sqlite:///{first / 'atlas.sqlite'}")
    with engine.begin() as connection:
        add_records(connection, shop.id, [claim])
    engine.dispose()
    (second / "atlas.sqlite").write_bytes((first / "atlas.sqlite").read_bytes())
    before = rows_by_table(first / "atlas.sqlite")

    with Atlases() as databases:
        databases.open(first)
        databases.open(second)
    after = rows_by_table(first / "atlas.sqlite")
    with sqlite3.connect(first / "atlas.sqlite") as connection:
        kinds = dict(connection.execute("select document, kind from document").fetchall())
        readers = dict(connection.execute("select document, readers from reading").fetchall())
        tracked = dict(connection.execute("select key, kind from tracked").fetchall())

    assert kinds == {
        "catalog/shop/rows.jsonl": "catalog",
        "catalog/shop/definitions/dataset/crm/v.sql": "catalog",
        "dataset:shop/crm/customer": "rendering",
        "codebase:shop/docs/terms.MD": "document",
        "codebase:shop/etl/load.py": "code",
    }
    assert readers == {
        "catalog/shop/rows.jsonl": '{"catalog-import": 1}',
        **{document: '{"atlas-extractor": 1}' for document, reader, _ in documents if reader == "agent"},
    }
    assert tracked == {"codebase:shop": "code", "system:shop": "catalog"}
    assert "" not in readers.values()
    assert column_shapes(first / "atlas.sqlite") == column_shapes(created_by_orm(tmp_path / "orm.sqlite"))
    assert [
        row
        for table in (orm.Coverage, orm.Person, orm.PersonRole, orm.Authority, orm.Speaker)
        for row in after[table.__tablename__]
    ] == []
    assert [row[:5] for row in after["document"]] == before["document"]
    assert [row[:6] for row in after["reading"]] == before["reading"]
    kept = set(before) - {"alembic_version", "document", "reading", "tracked"}
    assert {table: after[table] for table in kept} == {table: before[table] for table in kept}
    assert dump(first / "atlas.sqlite") == dump(second / "atlas.sqlite")


def test_a_concept_relation_same_as_of_a_store_at_0021_merges_after_the_migration(tmp_path: Path) -> None:
    """
    Arrange: a store at the revision before merges, with two concepts and a concept relation of the kind same_as.
    Act: open the store, which migrates it to the head, and read its merges.
    Assert: the subject is merged into the other.
    """
    path = atlas_dir(tmp_path)
    shop = Project(id="shop-0000", origin="example.com/acme/shop")
    report = Report(kind="report", origin="user", content="The user said so.")
    payloads: list[Payload] = [
        {"kind": "concept", "ref": concept("buyer"), "definition": "Who buys."},
        {"kind": "concept", "ref": concept("customer"), "definition": "A party that buys."},
        {"kind": "concept_relation", "subject": concept("buyer"), "relation": "same_as", "other": concept("customer")},
    ]
    claims = [
        Claim.record(parse(payload), report, Person(kind="person", name="ann"), datetime(2026, 12, 1, tzinfo=UTC))
        for payload in payloads
    ]
    store_at(path / "atlas.sqlite", "0021", [shop], {shop.id: claims})

    with Atlases() as databases, databases.open(path).reader.connect() as connection:
        merges = read_merges(connection)

    assert merges.kept_of == {"concept:buyer": "concept:customer"}


def test_migration_to_speakers_gives_a_passage_in_one_turn_its_person_and_drops_the_turns(tmp_path: Path) -> None:
    """
    Arrange: a store at the revision before speakers, with a transcript revision of two turns, and a claim in one
    turn, a claim over both turns and a claim on the line before the first turn.
    Act: open the store, which migrates it to the head.
    Assert: only the claim in one turn has a speaker, the person of that turn; the table of turns is gone, and every
    claim stays.
    """
    path = atlas_dir(tmp_path)
    shop = Project(id="shop-0000", origin="example.com/acme/shop")
    document = "transcript:sync/sync.txt"
    lines = ["Agenda.", "Ann: The customer table.", "It holds customers.", "More.", "Bob: The orders.", "Done."]

    def said(first: int, last: int) -> Claim:
        return Claim.record(
            parse({"kind": "description", "subject": dataset("crm", "customer"), "text": f"Lines {first}-{last}."}),
            Passage(
                kind="passage",
                document=document,
                revision="r1",
                first_line=first,
                last_line=last,
                quote=lines[first - 1],
            ),
            Agent(kind="agent", name="atlas-extractor", model="small"),
            datetime(2026, 12, 1, tzinfo=UTC),
        )

    inside, across, before_turns = said(2, 3), said(3, 5), said(1, 1)
    store_at(path / "atlas.sqlite", "0022", [shop], {})
    with sqlite3.connect(path / "atlas.sqlite") as connection:
        connection.execute(
            "insert into document (document, revision, text, about, reader, kind) "
            "values (?, 'r1', ?, 'transcript:sync', 'agent', 'transcript')",
            (document, "".join(f"{line}\n" for line in lines)),
        )
        connection.executemany(
            "insert into turn (document, revision, first_line, last_line, person) values (?, 'r1', ?, ?, ?)",
            [(document, 2, 4, "person:ann"), (document, 5, 6, "person:bob")],
        )
    engine = create_engine(f"sqlite:///{path / 'atlas.sqlite'}")
    with engine.begin() as connection:
        add_records(connection, shop.id, [inside, across, before_turns])
    engine.dispose()
    claims = rows_by_table(path / "atlas.sqlite")["claim"]

    with Atlases() as databases:
        databases.open(path)
    after = rows_by_table(path / "atlas.sqlite")

    assert after["speaker"] == [(inside.id, "person:ann")]
    assert "turn" not in after
    assert after["claim"] == claims


def test_migration_to_the_record_of_builds_moves_a_store_forward_and_back_without_loss(tmp_path: Path) -> None:
    """
    Arrange: a store at the revision before the record of builds, with a project and a claim.
    Act: open it, which migrates it to the head; then migrate it back to that revision.
    Assert: at the head the table of builds is empty and every other row stays; back at that revision the table is
    gone and every row is as it was before.
    """
    path = atlas_dir(tmp_path)
    shop = Project(id="shop-0000", origin="example.com/acme/shop")
    claim = Claim.record(
        parse({"kind": "concept", "ref": concept("churn"), "definition": "A customer who left."}),
        Report(kind="report", origin="user", content="The user said so."),
        Person(kind="person", name="ann"),
        datetime(2026, 12, 1, tzinfo=UTC),
    )
    store_at(path / "atlas.sqlite", "0023", [shop], {shop.id: [claim]})
    before = rows_by_table(path / "atlas.sqlite")

    with Atlases() as databases:
        databases.open(path)
    at_head = rows_by_table(path / "atlas.sqlite")
    engine = create_engine(f"sqlite:///{path / 'atlas.sqlite'}")
    config = migration_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0023")
    engine.dispose()
    back = rows_by_table(path / "atlas.sqlite")

    unchanged = set(before) - {"alembic_version", "schema_description"}
    assert at_head["build"] == []
    assert set(at_head) - set(before) == {"build"}
    assert {table: at_head[table] for table in unchanged} == {table: before[table] for table in unchanged}
    assert set(back) == set(before)
    assert {table: back[table] for table in unchanged} == {table: before[table] for table in unchanged}
    assert back["alembic_version"] == [("0023",)]
