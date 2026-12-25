from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy import URL, Engine, create_engine, event
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.pool import ConnectionPoolEntry

from agent_skills_mcp.atlas.tables import Base
from agent_skills_mcp.settings import ServerSettings


def set_pragmas(connection: DBAPIConnection, record: ConnectionPoolEntry) -> None:
    """SQLite takes these outside a transaction. After them the connection keeps one open, and DDL is part of it."""
    cursor = connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()
    connection.autocommit = False


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    database: Path
    range_max: PositiveInt
    lease_seconds: PositiveInt
    candidate_limit: PositiveInt = 10
    similarity: float = Field(default=0.5, gt=0, le=1)

    def get_engine(self) -> Engine:
        """
        Open the database at this version of the tables. No other code makes an engine.
        A new file gets the tables and the mark of the newest revision. An older file runs the revisions it lacks.
        A file that cannot reach this version raises, and the server does not start.
        """
        engine = create_engine(URL.create("sqlite", database=str(self.database)))
        event.listen(engine, "connect", set_pragmas)
        config = Config()
        config.set_main_option("script_location", "agent_skills_mcp.atlas:migrations")
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            if MigrationContext.configure(connection).get_current_revision() is None:
                Base.metadata.create_all(connection)
                command.stamp(config, "head")
            else:
                command.upgrade(config, "head")
        return engine


def build_settings(server: ServerSettings) -> Settings:
    user = server.current_user_settings()
    return Settings(
        database=server.data_dir / Path(user.atlas_database).expanduser(),
        range_max=user.atlas_range_max,
        lease_seconds=user.atlas_lease_seconds,
    )
