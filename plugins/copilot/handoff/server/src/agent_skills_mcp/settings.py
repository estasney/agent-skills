import os
from collections.abc import Collection, Mapping
from enum import StrEnum
from pathlib import Path

import yaml
from platformdirs import user_data_dir
from pydantic import ConfigDict, Field, JsonValue, PositiveInt, TypeAdapter, ValidationError
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    PyprojectTomlConfigSettingsSource,
    SettingsConfigDict,
)

from agent_skills_mcp.models.base import Model
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.problems import Problem, compact, field_names, invalid, shown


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
    atlas_dir: Path | None = None
    tool_groups: frozenset[ToolGroup] = frozenset(ToolGroup)
    user_settings: UserSettings | None = None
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
        return self.user_settings or load_user_settings(self.settings_file, self.tool_groups)


class BadSettings(ValueError):
    def __init__(self, path: Path, problems: list[str]) -> None:
        super().__init__("\n".join([f"The settings file {path} is wrong:", *problems]))


class BadRemoval(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(["These keys cannot be removed:", *(f"- {each}" for each in problems)]))


class BrokenFile(BadSettings):
    pass


def setting_group(name: str) -> ToolGroup:
    match name:
        case "atlas_database" | "atlas_range_max" | "atlas_lease_seconds" | "atlas_trigram_threshold":
            return ToolGroup.atlas
        case _:
            return ToolGroup.vexicon


def read_settings(path: Path) -> dict[object, object]:
    if not path.is_file():
        return {}
    try:
        found: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError as error:
        raise BrokenFile(path, [f"- it is not UTF-8 text: {error.reason} at byte {error.start}"]) from error
    except yaml.MarkedYAMLError as error:
        mark = error.problem_mark or error.context_mark
        where = f"line {mark.line + 1}" if mark else "the file"
        raise BrokenFile(path, [f"- {where} is not valid YAML: {error.problem or error.context}"]) from error
    except yaml.YAMLError as error:
        raise BrokenFile(path, [f"- it is not valid YAML: {error}"]) from error
    match found:
        case None:
            return {}
        case dict():
            return {**found}
        case _:
            raise BrokenFile(path, ["- it must hold one `key: value` line for each setting"])


def check_settings(path: Path, found: Mapping[object, object], groups: Collection[ToolGroup] | None) -> UserSettings:
    known = UserSettings.model_fields
    schema = compact(TypeAdapter(JsonValue).validate_python(UserSettings.model_json_schema()))
    problems = [
        Problem(name=str(key), sent=shown(value), wrong="This is not a setting", accepted=field_names(schema))
        for key, value in found.items()
        if str(key) not in known
    ]
    served = ToolGroup if groups is None else groups
    wanted = {str(key): value for key, value in found.items() if key in known and setting_group(str(key)) in served}
    try:
        settings = UserSettings.model_validate(wanted)
    except ValidationError as error:
        problems += [invalid(each, schema) for each in error.errors()]
        raise BadSettings(path, [each.line("holds") for each in problems]) from error
    if problems:
        raise BadSettings(path, [each.line("holds") for each in problems])
    return settings


def load_user_settings(path: Path, groups: Collection[ToolGroup] | None = None) -> UserSettings:
    """Missing or empty files give the defaults."""
    return check_settings(path, read_settings(path), groups)


def free_name(path: Path) -> Path:
    names = (path.with_name(f"{path.name}.broken{number or ''}") for number in range(1000))
    return next(name for name in names if not name.exists())


def save_user_settings(
    path: Path,
    changes: Mapping[str, object],
    remove: Collection[str] = (),
    groups: Collection[ToolGroup] | None = None,
) -> Path | None:
    try:
        current = read_settings(path)
        broken = None
    except BrokenFile:
        current = {}
        broken = free_name(path)
    keys = {str(key) for key in current}
    if refused := [
        *(
            f"{key} is a setting, and remove deletes only keys that are not settings"
            for key in remove
            if key in UserSettings.model_fields
        ),
        *(f"{key} is not in the file" for key in remove if key not in UserSettings.model_fields and key not in keys),
    ]:
        raise BadRemoval(refused)
    merged = {**{key: value for key, value in current.items() if str(key) not in remove}, **changes}
    check_settings(path, merged, groups)
    path.parent.mkdir(parents=True, exist_ok=True)
    if broken is not None:
        path.rename(broken)
    path.write_text(yaml.safe_dump(merged, sort_keys=False), encoding="utf-8")
    return broken
