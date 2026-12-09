"""claims that rest on other claims

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-09 18:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | Sequence[str] | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """
    New tables only. An earlier store holds no inferred claim, so no row moves and both tables start empty. The new
    comments of the claim table need no change of a stored table: SQLite keeps no comment.
    """
    op.create_table(
        "rests_on",
        sa.Column("claim", sa.Text(), nullable=False, comment="The inferred claim."),
        sa.Column("basis", sa.Text(), nullable=False, comment="A claim that the inferred claim rests on."),
        sa.ForeignKeyConstraint(["basis"], ["claim.id"], name=op.f("fk_rests_on_basis_claim")),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_rests_on_claim_claim")),
        sa.PrimaryKeyConstraint("claim", "basis", name=op.f("pk_rests_on")),
        comment="Each claim that an inferred claim rests on. It leaves force when one of them does.",
        sqlite_strict=True,
    )
    with op.batch_alter_table("rests_on", schema=None) as batch_op:
        batch_op.create_index("rests_on_basis", ["basis"], unique=False)
    op.create_table(
        "inference_mark",
        sa.Column("id", sa.Integer(), nullable=False, comment="Orders the marks of one claim."),
        sa.Column("claim", sa.Text(), nullable=False),
        sa.Column(
            "mark",
            sa.Text(),
            nullable=False,
            comment="'withdrawn': a claim that it rests on left force, or the exact inference no longer derives it. "
            "'restated': an inference run stated it again.",
        ),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_inference_mark_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inference_mark")),
        comment="When an inferred claim left force and when an inference run stated it again. While its latest "
        "mark is 'withdrawn', it stays stale.",
        sqlite_strict=True,
    )
    with op.batch_alter_table("inference_mark", schema=None) as batch_op:
        batch_op.create_index("inference_mark_claim", ["claim", "id"], unique=False)


def downgrade() -> None:
    raise RuntimeError(
        "revision 0017 cannot be undone: the earlier schema has no place for the claims that an inference rests on, "
        "so a downgrade would lose the force of inferred claims"
    )
