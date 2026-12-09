"""open elements as formula inputs

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-09 12:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | Sequence[str] | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """The comment only: an input of a formula can be an open element. No row changes."""
    with op.batch_alter_table("formula_input", schema=None) as batch_op:
        batch_op.alter_column(
            "field",
            existing_type=sa.Text(),
            existing_nullable=False,
            comment="The key of the field, or of an open element that the formula reads, such as a routine parameter.",
        )


def downgrade() -> None:
    with op.batch_alter_table("formula_input", schema=None) as batch_op:
        batch_op.alter_column(
            "field",
            existing_type=sa.Text(),
            existing_nullable=False,
            comment=None,
            existing_comment="The key of the field, or of an open element that the formula reads, such as a routine "
            "parameter.",
        )
