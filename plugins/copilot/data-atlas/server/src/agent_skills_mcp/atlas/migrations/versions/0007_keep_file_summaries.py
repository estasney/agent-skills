"""keep file summaries

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-07

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "file_summary",
        sa.Column("key", sa.Text(), nullable=False, comment="codebase:<name>."),
        sa.Column("path", sa.Text(), nullable=False, comment="Relative to the root of the codebase."),
        sa.Column("digest", sa.Text(), nullable=False, comment="SHA-256 of the file's bytes when it was summarized."),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("written", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("key", "path", name=op.f("pk_file_summary")),
        comment="A small model's one-line summary of a file of a tracked repo, kept across sessions.",
    )


def downgrade() -> None:
    op.drop_table("file_summary")
