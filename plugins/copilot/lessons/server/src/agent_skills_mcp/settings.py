import os
from datetime import timedelta
from enum import StrEnum
from pathlib import Path

import yaml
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


def default_data_dir() -> Path:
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

    def value(self) -> int:
        """The live value of `variable` if it is set to a positive whole number, else the documented default."""
        match self.variable and os.environ.get(self.variable, "").strip():
            case str() as text if text.isdigit() and int(text) > 0:
                return int(text)
            case _:
                return self.default


class AtlasSettings(Model):
    model_config = ConfigDict(extra="forbid", frozen=True)

    lease: timedelta = Field(
        default=timedelta(minutes=30), description="How long a worker holds a task before another can claim it."
    )
    max_attempts: PositiveInt = Field(default=3, description="Refused submissions after which a task fails.")
    listed_keys: PositiveInt = Field(
        default=40, description="The most keys of declared things that the result of a task claim lists."
    )
    listed_problems: PositiveInt = Field(default=20, description="The most problems that a refusal lists.")
    listed_open_names: PositiveInt = Field(
        default=10, description="The most names of open forms that the result of a task claim lists."
    )
    listed_matches: PositiveInt = Field(default=50, description="The most keys that atlas_find lists.")
    listed_concept_matches: PositiveInt = Field(
        default=3, description="The most existing concepts that atlas_concept_matches lists for one proposal."
    )
    listed_facts: PositiveInt = Field(
        default=60, description="The most lines of facts that atlas_about or atlas_rules lists for one thing."
    )
    listed_contents: PositiveInt = Field(
        default=200, description="The most contained things, such as the fields of a dataset, that atlas_about lists."
    )
    listed_assets: PositiveInt = Field(
        default=20, description="The most datasets and fields that store a concept that atlas_concept lists."
    )
    listed_steps: PositiveInt = Field(default=40, description="The most derivation lines that a trace lists.")
    listed_gaps: PositiveInt = Field(default=20, description="The most gap lines that a trace lists.")
    listed_words: PositiveInt = Field(
        default=50, description="The most words of field names that atlas_concept_candidates lists."
    )
    link_lines: PositiveInt = Field(
        default=3, description="The most matching lines that atlas_concept_links shows for one document."
    )
    bytes_per_token: PositiveFloat = Field(
        default=2.7,
        description="UTF-8 bytes of file text counted as one token when files are packed into summary batches. "
        "The server cannot call the token counting API, so this is the tokenizer's low end: the previous Claude "
        "tokenizer averages about 3.5 bytes per token on code, and Claude 4.7 and later models, Haiku 5.5 "
        "included, make about 30% more tokens for the same text (platform.claude.com/docs/en/about-claude/pricing). "
        "3.5 / 1.3 is about 2.7.",
    )
    generated_names: frozenset[str] = Field(
        default_factory=lambda: frozenset(
            {
                "uv.lock",
                "poetry.lock",
                "pdm.lock",
                "Pipfile.lock",
                "pixi.lock",
                "package-lock.json",
                "npm-shrinkwrap.json",
                "pnpm-lock.yaml",
                "bun.lock",
                "bun.lockb",
                "deno.lock",
                "composer.lock",
                "Cargo.lock",
                "Gopkg.lock",
                "glide.lock",
                "Package.resolved",
                "flake.lock",
                "MODULE.bazel.lock",
                "esy.lock",
                ".terraform.lock.hcl",
                "mise.lock",
                "apm.lock.yaml",
            }
        ),
        description="File names that the repo listing treats as machine-generated, so that no summary pass reads "
        "them. Each is a lockfile that GitHub Linguist marks as generated by name in lib/linguist/generated.rb, as "
        "most of them carry no generated header. A `linguist-generated` git attribute overrides this list both ways.",
    )
    query_rows: PositiveInt = Field(default=50, description="The most rows of one SQL statement of an agent.")
    query_line_width: PositiveInt = Field(
        default=300, description="The most characters of one row of an agent's SQL result before the row is cut."
    )
    query_time: timedelta = Field(
        default=timedelta(seconds=10), gt=timedelta(0), description="How long one SQL statement of an agent may run."
    )
    search_time: timedelta = Field(
        default=timedelta(seconds=5),
        gt=timedelta(0),
        description="How long atlas_find, or a build tool after it records, waits for the search index of things.",
    )
    run_budget_lines: PositiveInt | None = Field(
        default=None,
        description="The most lines of source text that the extract tasks of one run hold. Unset: a run has no limit.",
    )


class ServerSettings(BaseSettings):
    """Environment variables override `[tool.agent-skills-mcp]` in the server's pyproject.toml, read from the working directory."""

    model_config = SettingsConfigDict(
        env_prefix="AGENT_SKILLS_", extra="ignore", pyproject_toml_table_header=("tool", "agent-skills-mcp")
    )

    data_dir: Path = Field(default_factory=default_data_dir)
    vexicon_requirement: str | None = None
    tool_groups: frozenset[ToolGroup] = frozenset(ToolGroup)
    atlas: AtlasSettings = Field(default_factory=AtlasSettings)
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

    def atlas_path(self, user: UserSettings) -> Path:
        """The store file: the user's `atlas_store`, else `atlas.sqlite` in the data directory."""
        return user.atlas_store or self.data_dir / "atlas.sqlite"


def load_user_settings(path: Path) -> UserSettings:
    """Missing or empty files give the defaults."""
    if not path.is_file():
        return UserSettings()
    return UserSettings.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
