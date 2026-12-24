from datetime import datetime
from functools import cached_property
from pathlib import Path

from pydantic import Field, PositiveFloat, PositiveInt
from sqlalchemy import Engine

from agent_skills_mcp.atlas.database.engine import create_database_engine, migrate_database
from agent_skills_mcp.atlas.models.base import Closed
from agent_skills_mcp.models.settings import AtlasSettings
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.user_settings.find import find_atlas_database


class Settings(Closed):
    database: Path
    range_max: PositiveInt
    lease_seconds: PositiveFloat
    trigram_threshold: float = Field(gt=0, le=1)
    candidate_limit: PositiveInt = 10
    base: str = "urn:data-atlas:"

    @cached_property
    def engine(self) -> Engine:
        engine = create_database_engine(self.database)
        migrate_database(engine, self.base)
        return engine

    def compute_lease_end(self, now: datetime) -> float:
        return now.timestamp() + self.lease_seconds


def read_settings(server: ServerSettings, user: AtlasSettings) -> Settings:
    return Settings(
        database=find_atlas_database(server, user),
        range_max=user.atlas_range_max,
        lease_seconds=user.atlas_lease_seconds,
        trigram_threshold=user.atlas_trigram_threshold,
    )
