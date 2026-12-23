from collections.abc import Collection
from pathlib import Path

from fastmcp.exceptions import ValidationError as BadCall
from fastmcp.tools import Tool, ToolResult
from pydantic import Field, ValidationError

from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.user_settings.change import SettingsChange, build_settings_change
from agent_skills_mcp.user_settings.errors import BadRemoval, BadSettings
from agent_skills_mcp.user_settings.find import find_settings_file
from agent_skills_mcp.user_settings.groups import list_served_settings
from agent_skills_mcp.user_settings.save import save_user_settings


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
