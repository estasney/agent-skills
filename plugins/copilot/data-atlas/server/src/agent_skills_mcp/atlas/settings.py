from functools import cache
from pathlib import Path

from alembic import command
from alembic.config import Config
from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy import URL, Connection, Engine, create_engine, event, select, update
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.pool import ConnectionPoolEntry

from agent_skills_mcp.atlas.tables.history import Revision
from agent_skills_mcp.settings import ServerSettings


def set_sqlite_pragmas(connection: DBAPIConnection, record: ConnectionPoolEntry) -> None:
    """SQLite takes these outside a transaction. After them the connection keeps one open, and DDL is part of it."""
    cursor = connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()
    connection.autocommit = False


def close_revision(connection: Connection) -> None:
    """
    A commit closes the revision that the triggers opened for the changes of its transaction.
    A transaction that changed no table with history has no open revision, and this function writes nothing.
    So a transaction that changed nothing takes no write lock.
    """
    is_open = Revision.open == 0
    if connection.scalars(select(Revision.id).where(is_open)).first() is not None:
        connection.execute(update(Revision).where(is_open).values(open=None))


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    database: Path
    range_max: PositiveInt
    candidate_limit: PositiveInt = 10
    similarity: float = Field(default=0.5, gt=0, le=1)
    rdf_base: str = "urn:data-atlas:"

    def get_engine(self) -> Engine:
        """
        Open the database at this version of the tables. No other code makes an engine.
        A new file runs every migration, and an older file runs the migrations it lacks.
        A file that cannot reach this version raises, and the server does not start.
        Each commit on the engine closes its revision. This is all that the code does for the history.
        """
        engine = create_engine(URL.create("sqlite", database=str(self.database)))
        event.listen(engine, "connect", set_sqlite_pragmas)
        event.listen(engine, "commit", close_revision)
        config = Config()
        config.set_main_option("script_location", "agent_skills_mcp.atlas:migrations")
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        return engine


@cache
def get_settings() -> Settings:
    """The settings of the process, read once from the environment and the files that the server reads."""
    server = ServerSettings()
    user = server.current_user_settings()
    return Settings(
        database=server.data_dir / Path(user.atlas_database).expanduser(),
        range_max=user.atlas_range_max,
    )
