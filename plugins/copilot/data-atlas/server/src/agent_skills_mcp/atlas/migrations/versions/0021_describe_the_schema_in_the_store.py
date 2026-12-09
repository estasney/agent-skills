"""describe the schema in the store

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-09 20:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | Sequence[str] | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """
    A new table only, which the server fills from the comments of the code after each migration run. No row moves.
    The new comments of the other tables need no change of a stored table: SQLite keeps no comment. The default of
    `task.retries` stays: each store holds the default 0 that revision 0003 gave it, and the code now states it too.
    """
    op.create_table(
        "schema_description",
        sa.Column("table_name", sa.Text(), nullable=False, comment="The table or view."),
        sa.Column(
            "column_name",
            sa.Text(),
            nullable=False,
            comment="The column. Empty: the row describes the table or view itself.",
        ),
        sa.Column("description", sa.Text(), nullable=False, comment="What the table, view or column holds."),
        sa.PrimaryKeyConstraint("table_name", "column_name", name=op.f("pk_schema_description")),
        comment="Each table, view and column of the store in plain words, so that any SQLite client can read the "
        "store without the code of the server. The schema version is in alembic_version.",
        sqlite_strict=True,
    )


def downgrade() -> None:
    op.drop_table("schema_description")
