import os
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path

import yaml
from platformdirs import user_data_dir
from pydantic import ConfigDict, Field, PositiveInt
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    PyprojectTomlConfigSettingsSource,
    SettingsConfigDict,
)

from agent_skills_mcp.models.base import Model
from agent_skills_mcp.models.settings import UserSettings


def default_data_dir() -> Path:
    """Creates the directory when it is missing."""
    path = Path(user_data_dir("agent-skills", appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


class ToolGroup(StrEnum):
    """Tools that a plugin can turn on. `get_settings` is always on."""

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

    def value(self) -> int:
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

    data_dir: Path = Field(default_factory=default_data_dir)
    vexicon_requirement: str | None = None
    tool_groups: frozenset[ToolGroup] = frozenset(ToolGroup)
    user_settings: UserSettings | None = Field(
        default=None,
        description="Settings that the harness stores and passes in, one `AGENT_SKILLS_USER_SETTINGS__<KEY>` variable "
        "each, such as Claude Code's plugin userConfig. When set, the server neither reads nor writes `settings.yaml`.",
    )
    result_limits: tuple[ResultLimit, ...] = Field(
        default=(),
        description="The harness's limits on one text tool result, from the harness's MCP config. Paged tools "
        "keep each page within every one. None: one page holds the whole result.",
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

    @property
    def settings_file(self) -> Path:
        return self.data_dir / "settings.yaml"

    def current_user_settings(self) -> UserSettings:
        """The harness's settings if it passed them, else `settings.yaml`."""
        return self.user_settings or load_user_settings(self.settings_file)


def load_user_settings(path: Path) -> UserSettings:
    """Missing or empty files give the defaults."""
    if not path.is_file():
        return UserSettings()
    return UserSettings.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})


def save_user_settings(path: Path, changes: Mapping[str, object]) -> UserSettings:
    """
    Writes `changes` over the keys the file already sets and returns the result. Keys the file does not set keep
    their defaults and stay out of the file. Nothing is written when the result is not valid.
    """
    current: dict[str, object] = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.is_file() else {}
    merged = {**current, **changes}
    settings = UserSettings.model_validate(merged)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(merged, sort_keys=False), encoding="utf-8")
    return settings
