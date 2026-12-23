from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    columns = {each["name"] for each in sa.inspect(op.get_bind()).get_columns("annotation")}
    if "line" not in columns:
        op.add_column("annotation", sa.Column("line", sa.Integer))
