"""track repos and sources

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-04

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tracked",
        sa.Column("project", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False, comment="codebase:<name> or system:<name>."),
        sa.Column("root", sa.Text(), nullable=True, comment="Absolute path of the directory of a codebase."),
        sa.Column(
            "catalog_path",
            sa.Text(),
            nullable=True,
            comment="Absolute path of the catalog rows file of a system, imported at build time.",
        ),
        sa.Column(
            "patterns",
            sa.JSON(none_as_null=True),
            nullable=True,
            comment="Glob patterns of the files of a codebase, relative to its root.",
        ),
        sa.Column(
            "owner",
            sa.Text(),
            nullable=True,
            comment="Who is responsible for it: a person, a team or any text. Null when not given.",
        ),
        sa.Column("added", sa.Text(), nullable=False),
        sa.Column("untracked", sa.Text(), nullable=True, comment="Null while tracked."),
        sa.ForeignKeyConstraint(["project"], ["project.id"], name=op.f("fk_tracked_project_project")),
        sa.PrimaryKeyConstraint("project", "key", name=op.f("pk_tracked")),
        comment="A repository or system that the owner asked the atlas to track.",
    )


def downgrade() -> None:
    op.drop_table("tracked")
