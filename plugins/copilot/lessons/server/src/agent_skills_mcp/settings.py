import os
from enum import StrEnum
from pathlib import Path

from platformdirs import user_data_dir
from pydantic import ConfigDict, Field, PositiveFloat, PositiveInt
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    PyprojectTomlConfigSettingsSource,
    SettingsConfigDict,
)

from agent_skills_mcp.models.base import Model
from agent_skills_mcp.models.settings import UserSettings


def create_default_data_dir() -> Path:
    """Creates the directory when it is missing."""
    path = Path(user_data_dir("agent-skills", appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


class ToolGroup(StrEnum):
    """Tools that a plugin can turn on. `get_settings` is always on."""

    atlas = "atlas"
    handoffs = "handoffs"
    vexicon = "vexicon"


class ResultUnit(StrEnum):
    """What a harness counts to decide that a tool result is too large to show the agent."""

    characters = "characters"
    bytes = "bytes"
    tokens = "tokens"


class ResultLimit(Model):
    """
    One limit of the harness on one text tool result. Over it, the harness saves the result to a file and shows
    the agent only its path.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    unit: ResultUnit
    variable: str | None = Field(
        default=None, description="Environment variable that the harness reads for the limit, if it has one."
    )
    default: PositiveInt = Field(description="The limit that the harness documents for when `variable` is unset.")
    source: str = Field(description="Where the harness documents the limit.")

    def read_limit(self) -> int:
        """The live value of `variable` if it is set to a positive whole number, else the documented default."""
        match self.variable and os.environ.get(self.variable, "").strip():
            case str() as text if text.isdigit() and int(text) > 0:
                return int(text)
            case _:
                return self.default


class ServerSettings(BaseSettings):
    """Environment variables override `[tool.agent-skills-mcp]` in the server's pyproject.toml, read from the working directory."""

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
    atlas_dir: Path | None = Field(default=None, description="Folder of the Data Atlas project.")
    atlas_install_log: Path = Field(
        default=Path("data-atlas-install.log"), description="Relative to the data directory."
    )
    atlas_check_seconds: PositiveFloat = Field(
        default=10, description="Longest time that the check for an installed Data Atlas may take."
    )
    atlas_start_seconds: PositiveFloat = Field(
        default=10, description="Longest time that a second start of a failed Data Atlas may take to show its error."
    )
    tool_groups: frozenset[ToolGroup] = Field(
        default=frozenset(ToolGroup), description="Tool groups to serve, separated by commas."
    )
    user_settings: UserSettings | None = None
    result_limits: tuple[ResultLimit, ...] = Field(
        default=(),
        description="The harness's limits on one text tool result. They come from its MCP config. "
        "Each page of a paged tool fits every limit. Without a limit one page has the whole result.",
    )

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
