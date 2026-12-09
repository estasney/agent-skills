"""open field values and open relations

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-08 18:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | Sequence[str] | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def statement_table(name: str, comment: str, *columns: sa.Column[str]) -> None:
    """A table of one statement kind: an id, the claim, and the columns of the statement."""
    op.create_table(
        name,
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        *columns,
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f(f"fk_{name}_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{name}")),
        comment=comment,
        sqlite_strict=True,
    )


def upgrade() -> None:
    """
    New tables only. An earlier store holds no claim of an open form, so no row moves. A declaration of an open
    element is a row of `thing`, which exists already. A new kind name, field name or relation name needs no
    migration: each is a value of these tables.
    """
    statement_table(
        "open_field",
        "A value of a field that no known statement holds, one per field of an element.",
        sa.Column("element", sa.Text(), nullable=False, comment="The key of the element, of a known or an open kind."),
        sa.Column("field", sa.Text(), nullable=False, comment="The field name as written."),
        sa.Column("value", sa.Text(), nullable=False),
    )
    with op.batch_alter_table("open_field", schema=None) as batch_op:
        batch_op.create_index("open_field_element", ["element"], unique=False)
    statement_table(
        "open_relation",
        "The subject relates to the other by a kind that no known statement fits.",
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("relation", sa.Text(), nullable=False, comment="The kind name of the relation as written."),
        sa.Column("other", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True, comment="What the source says of the relation."),
    )
    with op.batch_alter_table("open_relation", schema=None) as batch_op:
        batch_op.create_index("open_relation_subject", ["subject"], unique=False)
        batch_op.create_index("open_relation_other", ["other"], unique=False)


def downgrade() -> None:
    raise RuntimeError(
        "revision 0015 cannot be undone: the earlier schema has no place for open field values and open relations, "
        "so a downgrade would lose their claims"
    )
