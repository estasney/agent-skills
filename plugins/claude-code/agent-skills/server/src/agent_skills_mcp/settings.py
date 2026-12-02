from functools import lru_cache
from pathlib import Path

import yaml
from platformdirs import user_data_dir
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from agent_skills_mcp.models.settings import UserSettings


def default_data_dir() -> Path:
    """Creates the directory when it is missing."""
    path = Path(user_data_dir("agent-skills", appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


class ServerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AGENT_SKILLS_", extra="ignore")

    data_dir: Path = Field(default_factory=default_data_dir)

    @property
    def settings_file(self) -> Path:
        return self.data_dir / "settings.yaml"


@lru_cache(maxsize=1)
def get_server_settings() -> ServerSettings:
    return ServerSettings()


def load_user_settings(path: Path) -> UserSettings:
    """Missing or empty files give the defaults."""
    if not path.is_file():
        return UserSettings()
    return UserSettings.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
