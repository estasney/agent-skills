from datetime import datetime
from functools import cached_property
from pathlib import Path

from pydantic import Field, PositiveFloat, PositiveInt
from sqlalchemy import URL, Engine, create_engine, event
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.pool import ConnectionPoolEntry

from agent_skills_mcp.atlas.database.migrate import migrate_database
from agent_skills_mcp.atlas.models.base import Closed
from agent_skills_mcp.models.settings import UserSettings


def set_pragmas(dbapi_connection: DBAPIConnection, record: ConnectionPoolEntry) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.close()
    dbapi_connection.autocommit = False


class Settings(Closed):
    database: Path
    range_max: PositiveInt
    lease_seconds: PositiveFloat
    trigram_threshold: float = Field(gt=0, le=1)
    candidate_limit: PositiveInt = 10
    base: str = "urn:data-atlas:"

    @cached_property
    def _engine(self) -> Engine:
        engine = create_engine(URL.create("sqlite", database=str(self.database)))
        event.listen(engine, "connect", set_pragmas)
        migrate_database(engine, self.base)
        return engine

    def get_engine(self) -> Engine:
        return self._engine

    def compute_lease_end(self, now: datetime) -> float:
        return now.timestamp() + self.lease_seconds


def build_settings(database: Path, user: UserSettings) -> Settings:
    return Settings(
        database=database,
        range_max=user.atlas_range_max,
        lease_seconds=user.atlas_lease_seconds,
        trigram_threshold=user.atlas_trigram_threshold,
    )
