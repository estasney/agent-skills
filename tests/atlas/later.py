from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path

import pytest
from alembic.config import Config

from agent_skills_mcp.atlas import db
from agent_skills_mcp.atlas.migrations import versions


def write_later_revision(folder: Path, statements: Sequence[str]) -> str:
    head = db.read_scripts().get_current_head()
    (folder / "later.py").write_text(
        f"""
import sqlalchemy as sa
from alembic import op

revision = "later"
down_revision = {head!r}
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("annotation", recreate="always", table_kwargs={{"sqlite_strict": True}}) as annotation:
        annotation.add_column(sa.Column("note", sa.Text()))
    for statement in {list(statements)!r}:
        op.execute(statement)
""",
        encoding="utf-8",
    )
    return "later"


def build_later_config(build: Callable[[], Config], folder: Path) -> Config:
    config = build()
    [released] = versions.__path__
    config.set_main_option("path_separator", "newline")
    config.set_main_option("version_locations", f"{released}\n{folder}")
    return config


def read_revisions_in(patched: pytest.MonkeyPatch, folder: Path) -> None:
    patched.setattr(db, "build_migration_config", partial(build_later_config, db.build_migration_config, folder))
    db.read_scripts.cache_clear()
