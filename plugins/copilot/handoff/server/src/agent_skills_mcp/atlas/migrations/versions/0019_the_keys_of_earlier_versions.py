"""the keys of earlier versions

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-09 09:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | Sequence[str] | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """
    A new table that holds each key that the store holds now, of a kind whose key holds a bare name. A written name
    meets these keys in its earlier forms. A new store holds no key, so its table starts empty.
    """
    op.create_table(
        "earlier_key",
        sa.Column("key", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_earlier_key")),
        comment="Each key of a kind that holds a bare name, as the store held it when this table was made. No later "
        "write adds a row. A store that the current version made holds none.",
        sqlite_strict=True,
    )
    op.execute(
        "insert into earlier_key (key) select key from thing where kind in "
        "('system', 'codebase', 'concept', 'rule', 'glossary', 'category', 'classification')"
    )


def downgrade() -> None:
    op.drop_table("earlier_key")
