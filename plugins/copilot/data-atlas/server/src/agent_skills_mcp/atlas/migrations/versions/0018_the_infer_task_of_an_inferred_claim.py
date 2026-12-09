"""the infer task of an inferred claim and the reasoner version of an infer task

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-09 21:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | Sequence[str] | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """
    A new table and a new column that may be empty. An earlier store holds no infer task, so no row moves, the
    table starts empty and the column of each earlier task is empty.
    """
    op.add_column(
        "task",
        sa.Column("reasoner", sa.Integer(), nullable=True, comment="The reasoner version that planned an infer task."),
    )
    op.create_table(
        "inferred_in",
        sa.Column("claim", sa.Text(), nullable=False, comment="An inferred claim that the run stated."),
        sa.Column(
            "lease",
            sa.Integer(),
            nullable=False,
            comment="The lease of the run. A reopened infer task keeps its id and gets a new lease.",
        ),
        sa.Column("dataset", sa.Text(), nullable=False, comment="The key of the dataset of the infer task."),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_inferred_in_claim_claim")),
        sa.ForeignKeyConstraint(["lease"], ["lease.id"], name=op.f("fk_inferred_in_lease_lease")),
        sa.PrimaryKeyConstraint("claim", "lease", name=op.f("pk_inferred_in")),
        comment="Each inferred claim that a run of an infer task stated, new or again. A later run of an infer task "
        "of the dataset withdraws what an earlier run stated and it does not state again.",
        sqlite_strict=True,
    )
    with op.batch_alter_table("inferred_in", schema=None) as batch_op:
        batch_op.create_index("inferred_in_dataset", ["dataset", "lease"], unique=False)


def downgrade() -> None:
    raise RuntimeError(
        "revision 0018 cannot be undone: the earlier schema has no place for the claims of a run of an infer task, so "
        "a downgrade would lose which inferences a later run replaces"
    )
