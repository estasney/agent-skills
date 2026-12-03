import threading
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import func, insert, select, text
from sqlalchemy.exc import OperationalError

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import AtlasDatabases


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
    entered = threading.Event()

    with AtlasDatabases() as first, AtlasDatabases() as second:
        other = second.open(root)

        def write() -> None:
            with other.writer.begin() as connection:
                entered.set()
                connection.execute(insert(orm.SourceMatch).values(home="system:crm", pattern="*.sql", document="b"))

        with first.open(root).writer.begin() as connection:
            connection.execute(insert(orm.SourceMatch).values(home="system:crm", pattern="*.sql", document="a"))
            thread = threading.Thread(target=write)
            thread.start()
            entered_while_held = entered.wait(0.5)
            with other.reader.connect() as reader:
                read_while_held = reader.execute(select(func.count()).select_from(orm.SourceMatch)).scalar_one()
        thread.join()
        with other.reader.connect() as reader:
            documents = reader.execute(select(orm.SourceMatch.document).order_by(orm.SourceMatch.document)).scalars()
            stored = list(documents)

    assert entered_while_held is False
    assert entered.is_set()
    assert read_while_held == 0
    assert stored == ["a", "b"]


def test_reader_refuses_writes(tmp_path: Path) -> None:
    """
    Arrange: an opened atlas database.
    Act: send a select, an insert, and a statement that turns query_only off followed by a write, on the reader.
    Assert: the select returns a row, and the database refuses both writes.
    """
    with AtlasDatabases() as databases:
        database = databases.open(atlas_dir(tmp_path))
        with database.reader.connect() as reader:
            count = reader.execute(text("select count(*) from task")).scalar_one()
            with pytest.raises(OperationalError, match="readonly"):
                reader.execute(text("insert into source_match values ('system:crm', '*.sql', 'a')"))
        with database.reader.connect() as reader:
            reader.execute(text("pragma query_only = off"))
            with pytest.raises(OperationalError, match="readonly"):
                reader.execute(text("delete from task"))

    assert count == 0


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
        with again.reader.connect() as reader:
            version = reader.execute(text("select version_num from alembic_version")).scalar_one()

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
    assert described.columns[3] == orm.ColumnDescription(name="status", comment="'required' or 'holds'.")
