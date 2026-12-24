from datetime import datetime
from functools import cached_property
from pathlib import Path

from pydantic import Field, PositiveFloat, PositiveInt
from sqlalchemy import Engine

from agent_skills_mcp.atlas.database.engine import create_database_engine, migrate_database
from agent_skills_mcp.atlas.models.base import Closed
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ServerSettings


class Settings(Closed):
    database: Path
    range_max: PositiveInt
    lease_seconds: PositiveFloat
    trigram_threshold: float = Field(gt=0, le=1)
    candidate_limit: PositiveInt = 10
    lock_seconds: PositiveFloat = 60
    base: str = "urn:data-atlas:"

    @cached_property
    def _engine(self) -> Engine:
        engine = create_database_engine(self.database, self.lock_seconds)
        migrate_database(engine, self.base)
        return engine

    def get_engine(self) -> Engine:
        return self._engine

    def compute_lease_end(self, now: datetime) -> float:
        return now.timestamp() + self.lease_seconds


def build_settings(server: ServerSettings, user: UserSettings) -> Settings:
    return Settings(
        database=server.find_atlas_database(user),
        range_max=user.atlas_range_max,
        lease_seconds=user.atlas_lease_seconds,
        trigram_threshold=user.atlas_trigram_threshold,
    )
