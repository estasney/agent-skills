"""scope sources and map connections

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-07

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tracked",
        sa.Column(
            "scopes",
            sa.JSON(none_as_null=True),
            nullable=True,
            comment="The parts of a system in use, each the first names of its dataset paths joined by '/'. Null: all.",
        ),
    )
    op.create_table(
        "connection",
        sa.Column("project", sa.Text(), nullable=False),
        sa.Column(
            "identifier",
            sa.Text(),
            nullable=False,
            comment="As the code spells it: a variable, a setting, a profile or any other name.",
        ),
        sa.Column("system", sa.Text(), nullable=False, comment="system:<name>."),
        sa.Column(
            "scope",
            sa.Text(),
            nullable=True,
            comment="The first names of the paths of the datasets it reaches, joined by '/'. Null: not known.",
        ),
        sa.Column(
            "note", sa.Text(), nullable=True, comment="How it was resolved: a file and line, or the user's words."
        ),
        sa.Column("written", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["project"], ["project.id"], name=op.f("fk_connection_project_project")),
        sa.PrimaryKeyConstraint("project", "identifier", name=op.f("pk_connection")),
        comment="An identifier that code uses for a connection, and the system it reaches.",
    )


def downgrade() -> None:
    op.drop_table("connection")
    op.drop_column("tracked", "scopes")
