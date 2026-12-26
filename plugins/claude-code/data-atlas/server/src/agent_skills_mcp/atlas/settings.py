from functools import cache
from pathlib import Path

from alembic import command
from alembic.config import Config
from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy import URL, Connection, Engine, create_engine, event
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.pool import ConnectionPoolEntry

from agent_skills_mcp.settings import ServerSettings


def set_sqlite_pragmas(connection: DBAPIConnection, record: ConnectionPoolEntry) -> None:
    cursor = connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def begin_immediate(connection: Connection) -> None:
    """Take the write lock of SQLite at the start, so a second call waits and does not fail after its read."""
    connection.exec_driver_sql("BEGIN IMMEDIATE")


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    database: Path
    range_max: PositiveInt
    lease_seconds: PositiveInt
    candidate_limit: PositiveInt = 10
    similarity: float = Field(default=0.5, gt=0, le=1)
    rdf_base: str = "urn:data-atlas:"

    def get_engine(self) -> Engine:
        """
        Open the database at this version of the tables. No other code makes an engine.
        A new file runs every revision, and an older file runs the revisions it lacks.
        A file that cannot reach this version raises, and the server does not start.
        """
        engine = create_engine(
            URL.create("sqlite", database=str(self.database)), connect_args={"isolation_level": None}
        )
        event.listen(engine, "connect", set_sqlite_pragmas)
        event.listen(engine, "begin", begin_immediate)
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
        lease_seconds=user.atlas_lease_seconds,
    )
