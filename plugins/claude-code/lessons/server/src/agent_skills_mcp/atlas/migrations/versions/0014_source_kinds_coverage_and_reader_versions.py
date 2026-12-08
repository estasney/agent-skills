"""source kinds, coverage and reader versions

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-08 15:00:00

"""

import json
from collections.abc import Sequence
from pathlib import PurePosixPath

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | Sequence[str] | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def kind_by_earlier_rule(document: str, reader: str, about: str) -> str:
    """The kind that the export derived from a document revision before the store recorded it."""
    if reader == "script" or document.startswith("catalog/"):
        return "catalog"
    if document == about and about.startswith("dataset:"):
        return "rendering"
    if PurePosixPath(document).suffix.casefold() in {".md", ".markdown", ".txt", ".rst", ".adoc"}:
        return "document"
    return "code"


def readers_by_earlier_rule(reader: str) -> str:
    """The readers of a revision that a reading saw before the store recorded them: each at version 1."""
    match reader:
        case "script":
            return json.dumps({"catalog-import": 1}, sort_keys=True)
        case "agent":
            return json.dumps({"atlas-extractor": 1}, sort_keys=True)
        case _:
            raise ValueError(f"a document has the reader {reader}, which is neither agent nor script")


def statement_table(name: str, comment: str, *columns: sa.Column[str]) -> None:
    """A table of one statement kind: an id, the claim, and the columns of the statement."""
    op.create_table(
        name,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        *columns,
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f(f"fk_{name}_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{name}")),
        comment=comment,
        sqlite_strict=True,
    )


def upgrade() -> None:
    """
    Each document revision gets the kind that the export derived from it before, so no export changes. Each
    reading gets version 1 of the reader of its revision. A tracked repository is of the kind code, a tracked
    system of the kind catalog. The coverage table starts empty: the next build of each source fills it.
    """
    connection = op.get_bind()
    # SQLite adds a column that is not null only with a default, so each column first gets the empty default and
    # each row its value. Claims, readings, tasks and kept rows refer to the two tables, and the migration runs with
    # foreign keys on. Each table is then built again without the default: its rows wait in a copy, the table is
    # dropped and created again, and the rows return. Deferred foreign keys let the rows that refer to it wait for
    # their parents within the transaction.
    connection.execute(sa.text("pragma defer_foreign_keys = on"))
    op.add_column("document", sa.Column("kind", sa.Text(), nullable=False, server_default=""))
    documents = connection.execute(sa.text("select document, revision, reader, about from document")).all()
    for document, revision_of_document, reader, about in documents:
        connection.execute(
            sa.text("update document set kind = :kind where document = :document and revision = :revision"),
            {
                "kind": kind_by_earlier_rule(document, reader, about),
                "document": document,
                "revision": revision_of_document,
            },
        )
    op.add_column("reading", sa.Column("readers", sa.Text(), nullable=False, server_default=""))
    for reader in ("agent", "script"):
        connection.execute(
            sa.text(
                "update reading set readers = :readers where exists (select 1 from document where "
                "document.document = reading.document and document.revision = reading.revision and "
                "document.reader = :reader)"
            ),
            {"readers": readers_by_earlier_rule(reader), "reader": reader},
        )
    # A reading whose revision has no document row cannot name the reader of that revision. The store gives it
    # the extractor, the reader of every document that a script does not read whole.
    connection.execute(
        sa.text("update reading set readers = :readers where readers = ''"),
        {"readers": readers_by_earlier_rule("agent")},
    )
    columns = "document, revision, text, about, reader, kind"
    connection.execute(sa.text(f"create table document_copy as select {columns} from document"))
    op.drop_table("document")
    op.create_table(
        "document",
        sa.Column("document", sa.Text(), nullable=False),
        sa.Column("revision", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("about", sa.Text(), nullable=False),
        sa.Column("reader", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("document", "revision", name=op.f("pk_document")),
        sqlite_strict=True,
    )
    connection.execute(sa.text(f"insert into document ({columns}) select {columns} from document_copy"))
    op.drop_table("document_copy")
    columns = "id, document, revision, recorded, project, producer_name, readers"
    connection.execute(sa.text(f"create table reading_copy as select {columns} from reading"))
    op.drop_index("reading_document", table_name="reading")
    op.drop_table("reading")
    op.create_table(
        "reading",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("document", sa.Text(), nullable=False),
        sa.Column("revision", sa.Text(), nullable=False),
        sa.Column("recorded", sa.Text(), nullable=False),
        sa.Column("project", sa.Text(), nullable=False),
        sa.Column("producer_name", sa.Text(), nullable=False),
        sa.Column("readers", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["document", "revision"],
            ["document.document", "document.revision"],
            name=op.f("fk_reading_document_document"),
        ),
        sa.ForeignKeyConstraint(["project"], ["project.id"], name=op.f("fk_reading_project_project")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reading")),
        sqlite_strict=True,
    )
    op.create_index("reading_document", "reading", ["document", "recorded"], unique=False)
    connection.execute(sa.text(f"insert into reading ({columns}) select {columns} from reading_copy"))
    op.drop_table("reading_copy")
    with op.batch_alter_table("tracked", schema=None) as batch_op:
        batch_op.add_column(sa.Column("kind", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "path",
                sa.Text(),
                nullable=True,
                comment="Absolute path of the file or folder of a document source, or of the file of a transcript.",
            )
        )
    connection.execute(
        sa.text(
            "update tracked set kind = case when substr(key, 1, 9) = 'codebase:' then 'code' "
            "when substr(key, 1, 7) = 'system:' then 'catalog' end"
        )
    )
    with op.batch_alter_table("tracked", schema=None) as batch_op:
        batch_op.alter_column(
            "kind",
            existing_type=sa.Text(),
            nullable=False,
            comment="The kind of the source: catalog, code, document, transcript, or another kind as given.",
        )
        batch_op.alter_column(
            "key",
            existing_type=sa.Text(),
            existing_nullable=False,
            comment="codebase:<name>, system:<name>, documents:<name> or transcript:<name>.",
        )

    op.create_table(
        "coverage",
        sa.Column("project", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False, comment="The key of the tracked source."),
        sa.Column(
            "part",
            sa.Text(),
            nullable=False,
            comment="A document name, or the key of the source, '/' and the relative path of a folder ending in '/'.",
        ),
        sa.Column("status", sa.Text(), nullable=False, comment="read, skipped or failed."),
        sa.Column("reason", sa.Text(), nullable=True, comment="Why it was skipped or failed. Null when read."),
        sa.ForeignKeyConstraint(["project"], ["project.id"], name=op.f("fk_coverage_project_project")),
        sa.PrimaryKeyConstraint("project", "source", "part", name=op.f("pk_coverage")),
        comment="Each part of a tracked source at its latest read: read, skipped with a reason, or failed with a "
        "reason.",
    )
    statement_table(
        "person",
        "The name of a declared person, as the source or the user gives it.",
        sa.Column("person", sa.Text(), nullable=False, comment="person:<name>."),
        sa.Column("name", sa.Text(), nullable=False),
    )
    statement_table(
        "person_role",
        "The role of a person, as the user or the source gives it.",
        sa.Column("person", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
    )
    statement_table(
        "authority",
        "The authority of a person that the user stated. Without a row: unknown.",
        sa.Column("person", sa.Text(), nullable=False),
        sa.Column("authority", sa.Text(), nullable=False, comment="authoritative, informed or unknown."),
    )
    op.create_table(
        "turn",
        sa.Column("document", sa.Text(), nullable=False),
        sa.Column("revision", sa.Text(), nullable=False),
        sa.Column("first_line", sa.Integer(), nullable=False),
        sa.Column("last_line", sa.Integer(), nullable=False),
        sa.Column("person", sa.Text(), nullable=False, comment="person:<name>: who speaks in the turn."),
        sa.ForeignKeyConstraint(
            ["document", "revision"], ["document.document", "document.revision"], name=op.f("fk_turn_document_document")
        ),
        sa.PrimaryKeyConstraint("document", "revision", "first_line", name=op.f("pk_turn")),
        comment="A turn of a transcript revision: the lines from a labelled line to the line before the next.",
        sqlite_strict=True,
    )
