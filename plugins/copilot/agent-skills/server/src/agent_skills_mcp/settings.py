from functools import lru_cache
from pathlib import Path

from platformdirs import user_data_dir
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def default_data_dir() -> Path:
    """Creates the directory when it is missing."""
    path = Path(user_data_dir("agent-skills", appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


class ServerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AGENT_SKILLS_", extra="ignore")

    data_dir: Path = Field(
        default_factory=default_data_dir,
        description="Root directory for the data that every harness shares.",
    )


@lru_cache(maxsize=1)
def get_server_settings() -> ServerSettings:
    return ServerSettings()
