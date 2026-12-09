"""the system of a repo

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-09 12:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | Sequence[str] | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("codebase_connection", schema=None) as batch_op:
        batch_op.alter_column(
            "identifier",
            existing_type=sa.Text(),
            existing_nullable=False,
            comment="As the code spells it: a variable, a setting, a profile or any other name. Empty: the system "
            "of the repo, which a unit that names no connection runs on.",
            existing_comment="As the code spells it: a variable, a setting, a profile or any other name.",
        )
    with op.batch_alter_table("assumption", schema=None) as batch_op:
        batch_op.alter_column(
            "identifier",
            existing_type=sa.Text(),
            existing_nullable=False,
            comment="A connection identifier, as in code. Empty: the system of the repo.",
            existing_comment="A connection identifier, as in code.",
        )


def downgrade() -> None:
    with op.batch_alter_table("assumption", schema=None) as batch_op:
        batch_op.alter_column(
            "identifier",
            existing_type=sa.Text(),
            existing_nullable=False,
            comment="A connection identifier, as in code.",
            existing_comment="A connection identifier, as in code. Empty: the system of the repo.",
        )
    with op.batch_alter_table("codebase_connection", schema=None) as batch_op:
        batch_op.alter_column(
            "identifier",
            existing_type=sa.Text(),
            existing_nullable=False,
            comment="As the code spells it: a variable, a setting, a profile or any other name.",
            existing_comment="As the code spells it: a variable, a setting, a profile or any other name. Empty: "
            "the system of the repo, which a unit that names no connection runs on.",
        )
