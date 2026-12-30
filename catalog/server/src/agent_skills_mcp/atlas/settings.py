import sqlite3
from functools import cache
from pathlib import Path

from alembic import command
from alembic.config import Config
from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy import URL, Connection, Engine, create_engine, event, select, update
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.pool import ConnectionPoolEntry

from agent_skills_mcp.atlas.names import split_trigrams_as_json
from agent_skills_mcp.atlas.tables.history import Revision
from agent_skills_mcp.settings import ServerSettings


def set_sqlite_pragmas(connection: DBAPIConnection, record: ConnectionPoolEntry) -> None:
    cursor = connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()
    connection.autocommit = False


def add_trigger_functions(connection: sqlite3.Connection, record: ConnectionPoolEntry) -> None:
    """Give a new connection the function that the triggers of the database call."""
    connection.create_function("split_trigrams", 1, split_trigrams_as_json, deterministic=True)


def close_revision(connection: Connection) -> None:
    """Close the open revision of the transaction."""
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
        """A new engine on the database. Each connection of it has the pragmas and the function of the triggers."""
        engine = create_engine(URL.create("sqlite", database=str(self.database)))
        event.listen(engine, "connect", set_sqlite_pragmas)
        event.listen(engine, "connect", add_trigger_functions)
        event.listen(engine, "commit", close_revision)
        return engine


def migrate_database(engine: Engine) -> None:
    """Bring the tables of the database to this version. A program that opens the database runs it one time, at its start."""
    config = Config()
    config.set_main_option("script_location", "agent_skills_mcp.atlas:migrations")
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


@cache
def get_settings() -> Settings:
    """The settings of the process, read once from the environment and the files that the server reads."""
    server = ServerSettings()
    user = server.current_user_settings()
    return Settings(
        database=server.data_dir / Path(user.atlas_database).expanduser(),
        range_max=user.atlas_range_max,
    )
