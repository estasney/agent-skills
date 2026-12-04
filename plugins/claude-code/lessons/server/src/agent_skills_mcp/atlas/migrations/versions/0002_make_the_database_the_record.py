"""make the database the record

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-03

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import sqlite

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "document",
        sa.Column("document", sa.Text(), nullable=False),
        sa.Column("revision", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False, comment="Empty when gone."),
        sa.Column("about", sa.Text(), nullable=False, comment="Key of the thing the document is about."),
        sa.Column(
            "reader", sa.Text(), nullable=False, comment="agent, or script when a script extracts all its claims."
        ),
        sa.PrimaryKeyConstraint("document", "revision", name=op.f("pk_document")),
        sqlite_strict=True,
    )
    op.create_table(
        "project",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("origin", sa.Text(), nullable=False, comment="Normalized origin URL, or path."),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_project")),
        sa.UniqueConstraint("origin", name=op.f("uq_project_origin")),
        sqlite_strict=True,
    )
    op.drop_table("source_file")
    with op.batch_alter_table("claim", schema=None) as batch_op:
        batch_op.add_column(sa.Column("project", sa.Text(), nullable=False))
        batch_op.create_foreign_key(batch_op.f("fk_claim_project_project"), "project", ["project"], ["id"])
        batch_op.create_foreign_key(
            batch_op.f("fk_claim_document_document"), "document", ["document", "revision"], ["document", "revision"]
        )

    with op.batch_alter_table("kept", schema=None) as batch_op:
        batch_op.create_foreign_key(batch_op.f("fk_kept_claim_claim"), "claim", ["claim"], ["id"])

    with op.batch_alter_table("reading", schema=None) as batch_op:
        batch_op.add_column(sa.Column("project", sa.Text(), nullable=False))
        batch_op.add_column(sa.Column("producer_name", sa.Text(), nullable=False))
        batch_op.create_foreign_key(
            batch_op.f("fk_reading_document_document"), "document", ["document", "revision"], ["document", "revision"]
        )
        batch_op.create_foreign_key(batch_op.f("fk_reading_project_project"), "project", ["project"], ["id"])

    with op.batch_alter_table("task", schema=None) as batch_op:
        batch_op.create_foreign_key(
            batch_op.f("fk_task_document_document"), "document", ["document", "revision"], ["document", "revision"]
        )
        batch_op.drop_column("lines")
        batch_op.drop_column("about")
        batch_op.add_column(
            sa.Column("batch", sa.Text(), nullable=False, comment="The planner's group. One agent works one batch.")
        )
        batch_op.add_column(sa.Column("position", sa.Integer(), nullable=False, comment="Order in the batch."))
        batch_op.create_index("task_by_batch", ["batch", "kind", "position"], unique=False)

    with op.batch_alter_table("verdict", schema=None) as batch_op:
        batch_op.create_foreign_key(batch_op.f("fk_verdict_claim_claim"), "claim", ["claim"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("verdict", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_verdict_claim_claim"), type_="foreignkey")

    with op.batch_alter_table("task", schema=None) as batch_op:
        batch_op.drop_index("task_by_batch")
        batch_op.drop_column("position")
        batch_op.drop_column("batch")
        batch_op.add_column(
            sa.Column("about", sa.Text(), nullable=False, comment="Key of the thing the unit's document is about.")
        )
        batch_op.add_column(sa.Column("lines", sqlite.JSON(), nullable=False))
        batch_op.drop_constraint(batch_op.f("fk_task_document_document"), type_="foreignkey")

    with op.batch_alter_table("reading", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_reading_project_project"), type_="foreignkey")
        batch_op.drop_constraint(batch_op.f("fk_reading_document_document"), type_="foreignkey")
        batch_op.drop_column("producer_name")
        batch_op.drop_column("project")

    with op.batch_alter_table("kept", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_kept_claim_claim"), type_="foreignkey")

    with op.batch_alter_table("claim", schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f("fk_claim_document_document"), type_="foreignkey")
        batch_op.drop_constraint(batch_op.f("fk_claim_project_project"), type_="foreignkey")
        batch_op.drop_column("project")

    op.create_table(
        "source_file",
        sa.Column("path", sa.TEXT(), nullable=False),
        sa.Column("loaded_bytes", sa.INTEGER(), nullable=False),
        sa.Column("loaded_lines", sa.INTEGER(), nullable=False),
        sa.Column("tail_start", sa.INTEGER(), nullable=False),
        sa.Column("tail_hash", sa.TEXT(), nullable=False),
        sa.PrimaryKeyConstraint("path", name=op.f("pk_source_file")),
        sqlite_strict=True,
    )
    op.drop_table("project")
    op.drop_table("document")
