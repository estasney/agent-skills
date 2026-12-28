from typing import Literal

from alembic import context
from alembic.autogenerate.api import AutogenContext
from sqlalchemy import Connection, create_engine

from agent_skills_mcp.atlas.tables.base import Base, LetteredIdColumn


def render_id_column(kind: str, value: object, autogen: AutogenContext) -> str | Literal[False]:
    """A migration has an id column as the integer that the database stores."""
    return "sa.Integer()" if isinstance(value, LetteredIdColumn) else False


def run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection, target_metadata=Base.metadata, render_as_batch=True, render_item=render_id_column
    )
    with context.begin_transaction():
        context.run_migrations()


match context.config.attributes.get("connection"), context.config.get_main_option("sqlalchemy.url"):
    case Connection() as connection, _:
        run_migrations(connection)
    case None, str(url):
        with create_engine(url).begin() as connection:
            run_migrations(connection)
    case _:
        raise ValueError("Alembic needs the connection of Settings.get_engine or the URL of alembic.ini")
