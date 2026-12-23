from collections.abc import Collection
from pathlib import Path
from types import new_class
from typing import Annotated

from fastmcp.exceptions import ToolError
from fastmcp.exceptions import ValidationError as BadCall
from fastmcp.server.context import Context
from fastmcp.tools import Tool, ToolResult
from pydantic import ConfigDict, Field, ValidationError

from agent_skills_mcp.atlas.variables import find_atlas_database
from agent_skills_mcp.deps import GetServerSettingsDep
from agent_skills_mcp.models.base import Model
from agent_skills_mcp.models.reports import SettingsReport, UsedSettings
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ServerSettings, ToolGroup
from agent_skills_mcp.text_tools import record_tool
from agent_skills_mcp.user_settings.errors import BadRemoval, BadSettings
from agent_skills_mcp.user_settings.find import find_settings_file, find_user_settings
from agent_skills_mcp.user_settings.groups import list_served_settings
from agent_skills_mcp.user_settings.save import save_user_settings
from agent_skills_mcp.vexicon.paths import build_vexicon_paths


class SettingsChange(Model):
    model_config = ConfigDict(extra="forbid")

    remove: list[str] | None = Field(
        default=None,
        description="Keys to delete from the file because they are not settings, such as a misspelled one.",
    )


def select_used_settings(settings: ServerSettings) -> UsedSettings:
    current = find_user_settings(settings)
    served = list_served_settings(settings.tool_groups)
    return UsedSettings.model_validate(
        {
            name: getattr(current, name)
            for name in UserSettings.model_fields
            if name in served and (settings.user_settings is None or name in settings.user_settings.model_fields_set)
        }
    )


def build_settings_report(settings: ServerSettings) -> SettingsReport:
    return SettingsReport(
        settings_file=None if settings.user_settings is not None else str(find_settings_file(settings)),
        data_dir=str(settings.data_dir),
        settings=select_used_settings(settings),
        vexicon=build_vexicon_paths(settings),
        atlas_database=str(find_atlas_database(settings, find_user_settings(settings)))
        if ToolGroup.atlas in settings.tool_groups
        else None,
    )


def describe_save(path: Path, changes: Collection[str], remove: Collection[str], moved: Path | None) -> str:
    return ". ".join(
        [
            *([f"Saved {', '.join(changes)} to {path}"] if changes else []),
            *([f"Removed {', '.join(dict.fromkeys(remove))} from {path}"] if remove else []),
            *(
                [f"The old file was not valid, so it is now {moved}. Settings not passed use their defaults"]
                if moved
                else []
            ),
        ]
    )


@record_tool
async def get_settings(
    ctx: Context,
    settings: ServerSettings = GetServerSettingsDep,
) -> SettingsReport:
    """Return the user's agent-skills settings, the file that holds them, the vexicon paths and the Data Atlas database."""
    try:
        return build_settings_report(settings)
    except (OSError, BadSettings) as error:
        raise ToolError(str(error)) from error


def build_settings_change(groups: Collection[ToolGroup]) -> type[SettingsChange]:
    served = list_served_settings(groups)
    fields = {
        name: Annotated[field.annotation | None, Field(description=field.description), *field.metadata]
        for name, field in UserSettings.model_fields.items()
        if name in served
    }
    return new_class(
        SettingsChange.__name__,
        (SettingsChange,),
        exec_body=lambda body: body.update({**dict.fromkeys(fields), "__annotations__": fields}),
    )


class UpdateSettings(Tool):
    settings: ServerSettings = Field(exclude=True)
    change: type[SettingsChange] = Field(exclude=True)

    def parse_change(self, arguments: dict[str, object]) -> SettingsChange:
        try:
            return self.change.model_validate(arguments)
        except ValidationError as error:
            raise BadCall(str(error)) from error

    async def run(self, arguments: dict[str, object]) -> ToolResult:
        change = self.parse_change(arguments)
        changes = change.model_dump(exclude={"remove"}, exclude_none=True)
        remove = change.remove or []
        if not changes and not remove:
            return ToolResult(content="No setting given. Nothing changed.", is_error=True)
        path = find_settings_file(self.settings)
        try:
            moved = save_user_settings(path, changes, remove, self.settings.tool_groups)
        except (OSError, BadRemoval, BadSettings) as error:
            return ToolResult(content=f"Nothing was saved. {error}", is_error=True)
        return ToolResult(content=describe_save(path, changes, remove, moved))


SETTINGS_TOOLS = [get_settings]


def build_settings_file_tools(settings: ServerSettings) -> list[Tool]:
    if not list_served_settings(settings.tool_groups):
        return []
    change = build_settings_change(settings.tool_groups)
    return [
        UpdateSettings(
            name="update_settings",
            description="Change the user's agent-skills settings. Only the settings you pass change. "
            "Use only when the user asks.\n"
            "It also repairs a wrong settings file. Pass a correct value, or remove a key that is not a setting. "
            "A file that is not valid YAML is kept under another name, and a new file gets only the settings you pass.",
            parameters=change.model_json_schema(),
            settings=settings,
            change=change,
        )
    ]
