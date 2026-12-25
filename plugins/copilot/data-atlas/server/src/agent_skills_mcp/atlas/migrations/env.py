from alembic import context
from sqlalchemy import Connection, create_engine

from agent_skills_mcp.atlas.tables import Base


def run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata, render_as_batch=True)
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
