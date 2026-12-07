"""never reuse a lease id

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-07

"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table(
        "lease", schema=None, recreate="always", table_kwargs={"sqlite_autoincrement": True}
    ) as batch_op:
        batch_op.create_table_comment(
            "One worker's hold on a task. Its id is the lease id, never used again.",
            existing_comment="One worker's hold on a task. Its id is the lease id.",
        )


def downgrade() -> None:
    with op.batch_alter_table(
        "lease", schema=None, recreate="always", table_kwargs={"sqlite_autoincrement": False}
    ) as batch_op:
        batch_op.create_table_comment(
            "One worker's hold on a task. Its id is the lease id.",
            existing_comment="One worker's hold on a task. Its id is the lease id, never used again.",
        )
