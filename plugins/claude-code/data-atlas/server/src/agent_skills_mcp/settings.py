from enum import StrEnum
from pathlib import Path

from platformdirs import user_data_dir
from pydantic import Field, PositiveFloat
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    PyprojectTomlConfigSettingsSource,
    SettingsConfigDict,
)

from agent_skills_mcp.models.settings import UserSettings


def create_default_data_dir() -> Path:
    path = Path(user_data_dir("agent-skills", appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


class ToolGroup(StrEnum):
    """Tools that a plugin can turn on. `get_settings` is always on."""

    atlas = "atlas"
    handoffs = "handoffs"
    vexicon = "vexicon"


class ServerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AGENT_SKILLS_",
        env_nested_delimiter="__",
        env_ignore_empty=True,
        extra="ignore",
        pyproject_toml_table_header=("tool", "agent-skills-mcp"),
    )

    data_dir: Path = Field(default_factory=create_default_data_dir)
    settings_file: Path = Field(default=Path("settings.yaml"), description="Relative to the data directory.")
    handoffs_dir: Path = Field(default=Path("handoffs"), description="Relative to the data directory.")
    vexicon_requirement: str | None = None
    vexicon_chroma: Path = Field(default=Path("vexicon/chroma"), description="Relative to the data directory.")
    vexicon_index_db: Path = Field(default=Path("vexicon/hybrid.db"), description="Relative to the data directory.")
    vexicon_check_seconds: PositiveFloat = Field(
        default=10, description="Longest time that the check for an installed vexicon may take."
    )
    tool_groups: frozenset[ToolGroup] = Field(
        default=frozenset(ToolGroup), description="Tool groups to serve, separated by commas."
    )
    user_settings: UserSettings | None = None

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return init_settings, env_settings, PyprojectTomlConfigSettingsSource(settings_cls)
