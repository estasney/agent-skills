"""system kinds, owners, keys, indexes and classifications

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-08 12:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | Sequence[str] | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def statement_table(name: str, comment: str, *columns: sa.Column[str] | sa.Column[int]) -> None:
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
    New tables only. An earlier store holds no claim of the new statement kinds, so no row moves. A relationship
    that an earlier catalog import stated from a foreign key row stays a relationship.
    """
    statement_table(
        "system_kind",
        "The kind of a system. A system without a row has no kind.",
        sa.Column("system", sa.Text(), nullable=False),
        sa.Column(
            "system_kind",
            sa.Text(),
            nullable=False,
            comment="relational_database, file_store, message_stream, interface or application.",
        ),
        sa.Column("product", sa.Text(), nullable=True, comment="The database product or platform, as the source says."),
    )
    statement_table(
        "owner",
        "Who owns a system, dataset or codebase, as the source says.",
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
    )
    statement_table(
        "primary_key",
        "One field of the primary key of a dataset, one row per field.",
        sa.Column("dataset", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, comment="The place of the field in the key, from 1."),
        sa.Column("field", sa.Text(), nullable=False),
    )
    with op.batch_alter_table("primary_key", schema=None) as batch_op:
        batch_op.create_index("primary_key_dataset", ["dataset"], unique=False)
    statement_table(
        "foreign_key",
        "One pair of fields of a foreign key: the field of the dataset refers to the referenced field.",
        sa.Column("dataset", sa.Text(), nullable=False, comment="The dataset that holds the key."),
        sa.Column("referenced_dataset", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True, comment="The constraint name."),
        sa.Column("position", sa.Integer(), nullable=False, comment="The place of the pair in the key, from 1."),
        sa.Column("field", sa.Text(), nullable=False),
        sa.Column("referenced_field", sa.Text(), nullable=False),
    )
    with op.batch_alter_table("foreign_key", schema=None) as batch_op:
        batch_op.create_index("foreign_key_dataset", ["dataset"], unique=False)
        batch_op.create_index("foreign_key_referenced_dataset", ["referenced_dataset"], unique=False)
    statement_table(
        "dataset_index",
        "One field of an index of a dataset, one row per field.",
        sa.Column("dataset", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_unique", sa.Integer(), nullable=False, comment="1 for a unique index, else 0."),
        sa.Column("position", sa.Integer(), nullable=False, comment="The place of the field in the index, from 1."),
        sa.Column("field", sa.Text(), nullable=False),
    )
    with op.batch_alter_table("dataset_index", schema=None) as batch_op:
        batch_op.create_index("dataset_index_dataset", ["dataset"], unique=False)
    statement_table(
        "classification",
        "The name and description of a declared classification.",
        sa.Column("classification", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
    )
    statement_table(
        "classification_assignment",
        "A classification on a concept, system, namespace, dataset or field.",
        sa.Column("classification", sa.Text(), nullable=False),
        sa.Column("target", sa.Text(), nullable=False),
        sa.Column(
            "propagate", sa.Integer(), nullable=False, comment="1 when Atlas passes it to derived assets, else 0."
        ),
    )
    with op.batch_alter_table("classification_assignment", schema=None) as batch_op:
        batch_op.create_index("classification_assignment_target", ["target"], unique=False)


def downgrade() -> None:
    raise RuntimeError(
        "revision 0013 cannot be undone: the earlier schema has no place for system kinds, owners, keys, indexes and "
        "classifications, so a downgrade would lose their claims"
    )
