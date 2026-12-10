"""the reader names the speaker

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-10 12:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: str | Sequence[str] | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """
    A claim whose passage lies in one turn of its revision gets the person of that turn as its speaker, in force or
    not. A passage whose lines lie in more than one turn, or outside every turn, gets no speaker. Then the turns go.
    """
    op.create_table(
        "speaker",
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("person", sa.Text(), nullable=False, comment="person:<name>: who says the passage."),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_speaker_claim_claim")),
        sa.PrimaryKeyConstraint("claim", name=op.f("pk_speaker")),
        comment="The person who says the passage of a claim, as its reader named them. The latest accepted "
        "submission of a claim decides its row.",
        sqlite_strict=True,
    )
    op.execute(
        "insert into speaker (claim, person) "
        "select claim.id, turn.person from claim join turn "
        "on turn.document = claim.document and turn.revision = claim.revision "
        "and turn.first_line <= claim.first_line and claim.last_line <= turn.last_line "
        "where claim.evidence_kind = 'passage' "
        "order by claim.id"
    )
    op.drop_table("turn")


def downgrade() -> None:
    """The earlier schema reads the speaker of a passage from turns, which the store no longer holds."""
    op.create_table(
        "turn",
        sa.Column("document", sa.Text(), nullable=False),
        sa.Column("revision", sa.Text(), nullable=False),
        sa.Column("first_line", sa.Integer(), nullable=False),
        sa.Column("last_line", sa.Integer(), nullable=False),
        sa.Column("person", sa.Text(), nullable=False, comment="person:<name>: who speaks in the turn."),
        sa.ForeignKeyConstraint(
            ["document", "revision"], ["document.document", "document.revision"], name=op.f("fk_turn_document_document")
        ),
        sa.PrimaryKeyConstraint("document", "revision", "first_line", name=op.f("pk_turn")),
        comment="A turn of a transcript revision: the lines from a labelled line to the line before the next.",
        sqlite_strict=True,
    )
    op.drop_table("speaker")
