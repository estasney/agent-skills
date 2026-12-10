"""the record of a build

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-10 18:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | Sequence[str] | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """A new table only, which starts empty. No row moves: the first report of each project records its first build."""
    op.create_table(
        "build",
        sa.Column("id", sa.Integer(), nullable=False, comment="Increases with each build of the store."),
        sa.Column("project", sa.Text(), nullable=False, comment="The project of the build."),
        sa.Column(
            "since",
            sa.Text(),
            nullable=True,
            comment="The end of the window of the build before, UTC ISO 8601. Null for the first build of the "
            "project: its window starts with the first claim.",
        ),
        sa.Column(
            "until",
            sa.Text(),
            nullable=False,
            comment="The time of the report that recorded the build, UTC ISO 8601.",
        ),
        sa.ForeignKeyConstraint(["project"], ["project.id"], name=op.f("fk_build_project_project")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_build")),
        comment="A build of a project, as its report saw it. Its window is the time after since up to until.",
        sqlite_strict=True,
    )
    op.create_index("build_project", "build", ["project", "id"], unique=False)


def downgrade() -> None:
    op.drop_index("build_project", table_name="build")
    op.drop_table("build")
