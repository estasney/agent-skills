"""merges of elements

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-09 18:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | Sequence[str] | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """
    A new table only. An earlier store holds no same-as statement, so no row moves. A concept relation of the kind
    `same_as` stays in `concept_relation`: the lookups and the export read it as a merge from there.
    """
    op.create_table(
        "same_as",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("merged", sa.Text(), nullable=False, comment="The key of the element that the statement merges."),
        sa.Column("kept", sa.Text(), nullable=False, comment="The key of the element that the statement keeps."),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_same_as_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_same_as")),
        comment="Two elements are one element: a merge. Each statement about the merged element counts for the kept "
        "element. The lookups and the export choose the kept element of each group of merges.",
        sqlite_strict=True,
    )
    with op.batch_alter_table("same_as", schema=None) as batch_op:
        batch_op.create_index("same_as_merged", ["merged"], unique=False)
        batch_op.create_index("same_as_kept", ["kept"], unique=False)


def downgrade() -> None:
    raise RuntimeError(
        "revision 0022 cannot be undone: the earlier schema has no place for same-as statements, so a downgrade "
        "would lose their claims"
    )
