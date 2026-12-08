"""glossaries, categories and term fields

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-08 09:00:00

"""

import hashlib
import json
import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | Sequence[str] | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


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


def default_glossary_rows(project: str, recorded: str) -> tuple[str, str, str, str]:
    """
    The key of the default glossary of a project and the id, the record and the bare name of its declaration, as
    the script that adds a project writes them.
    """
    bare = "-".join(re.findall("[a-z0-9]+", project.lower()))
    statement = {"kind": "glossary", "ref": {"kind": "glossary", "glossary": bare}, "name": project}
    evidence = {"kind": "report", "origin": "locate", "content": f"The default glossary of project {project}."}
    hashed = json.dumps({"statement": statement, "evidence": evidence}, sort_keys=True)
    claim = f"c-{hashlib.sha256(hashed.encode()).hexdigest()[:16]}"
    record = {
        "id": claim,
        "statement": statement,
        "evidence": evidence,
        "producer": {"kind": "script", "name": "locate"},
        "recorded": recorded,
    }
    return f"glossary:{bare}", claim, json.dumps(record), bare


def upgrade() -> None:
    statement_table(
        "glossary",
        "The name that a glossary declaration gives.",
        sa.Column("glossary", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
    )
    statement_table(
        "category",
        "A category of terms, as a category declaration gives it.",
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("glossary", sa.Text(), nullable=False, comment="The glossary that holds the category."),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("parent", sa.Text(), nullable=True, comment="The category that holds it, in the same glossary."),
    )
    with op.batch_alter_table("category", schema=None) as batch_op:
        batch_op.create_index("category_glossary", ["glossary"], unique=False)
    statement_table(
        "concept_glossary",
        "The glossary of a concept. A concept without a row is in the default glossary of its project.",
        sa.Column("concept", sa.Text(), nullable=False),
        sa.Column("glossary", sa.Text(), nullable=False),
    )
    statement_table(
        "concept_category",
        "A concept is in a category of its glossary.",
        sa.Column("concept", sa.Text(), nullable=False),
        sa.Column("category", sa.Text(), nullable=False),
    )
    with op.batch_alter_table("concept_category", schema=None) as batch_op:
        batch_op.create_index("concept_category_category", ["category"], unique=False)
    statement_table(
        "abbreviation",
        "The short form of the name of a concept.",
        sa.Column("concept", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
    )
    statement_table(
        "usage",
        "How a concept is used.",
        sa.Column("concept", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
    )
    op.create_table(
        "default_glossary",
        sa.Column("project", sa.Text(), nullable=False),
        sa.Column("glossary", sa.Text(), nullable=False, comment="Key of the glossary."),
        sa.ForeignKeyConstraint(["project"], ["project.id"], name=op.f("fk_default_glossary_project_project")),
        sa.PrimaryKeyConstraint("project", name=op.f("pk_default_glossary")),
        comment="The default glossary of each project: a concept without a glossary statement is in it.",
        sqlite_strict=True,
    )
    connection = op.get_bind()
    store_latest = connection.execute(sa.text("select max(recorded) from claim")).scalar_one()
    for (project,) in connection.execute(sa.text("select id from project order by id")).all():
        project_latest = connection.execute(
            sa.text("select max(recorded) from claim where project = :project"), {"project": project}
        ).scalar_one()
        # The time of the latest claim of the project, else of the store, else the creation time of this revision:
        # a migration reads no clock, so two migrations of one store give equal stores.
        recorded = project_latest or store_latest or "2026-12-08T09:00:00.000000+00:00"
        key, claim, record, bare = default_glossary_rows(project, recorded)
        values = {"project": project, "key": key, "claim": claim, "record": record, "bare": bare, "at": recorded}
        connection.execute(sa.text("insert into default_glossary (project, glossary) values (:project, :key)"), values)
        added = connection.execute(
            sa.text(
                "insert into claim (id, project, kind, state, producer_kind, producer_name, evidence_kind, recorded, "
                "record) values (:claim, :project, 'glossary', 'unverified', 'script', 'locate', 'report', :at, "
                ":record) on conflict do nothing"
            ),
            values,
        ).rowcount
        if added:
            connection.execute(sa.text("insert into mention (claim, key) values (:claim, :key)"), values)
            connection.execute(
                sa.text(
                    "insert into thing (key, kind, container, name, claim) values (:key, 'glossary', null, :bare, "
                    ":claim) on conflict do nothing"
                ),
                values,
            )
            connection.execute(
                sa.text("insert into glossary (claim, glossary, name) values (:claim, :key, :project)"), values
            )


def downgrade() -> None:
    raise RuntimeError(
        "revision 0012 cannot be undone: the earlier schema has no place for glossaries, categories, abbreviations "
        "and usages, so a downgrade would lose their claims"
    )
