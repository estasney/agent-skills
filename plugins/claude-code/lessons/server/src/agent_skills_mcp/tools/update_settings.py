from fastmcp.exceptions import ValidationError as BadCall
from fastmcp.tools import Tool, ToolResult
from pydantic import Field, ValidationError

from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.user_settings.change import SettingsChange, build_settings_change
from agent_skills_mcp.user_settings.find import find_settings_file
from agent_skills_mcp.user_settings.groups import list_served_settings
from agent_skills_mcp.user_settings.save import save_user_settings


class UpdateSettings(Tool):
    settings: ServerSettings = Field(exclude=True)
    change: type[SettingsChange] = Field(exclude=True)

    def parse_change(self, arguments: dict[str, object]) -> SettingsChange:
        try:
            return self.change.model_validate(arguments)
        except ValidationError as error:
            raise BadCall(str(error)) from error

    async def run(self, arguments: dict[str, object]) -> ToolResult:
        changes = self.parse_change(arguments).list_changes()
        if not changes:
            return ToolResult(content="No setting given. Nothing changed.", is_error=True)
        path = find_settings_file(self.settings)
        save_user_settings(path, changes, self.settings.tool_groups)
        return ToolResult(content=f"Saved {', '.join(changes)} to {path}")


def build_settings_file_tools(settings: ServerSettings) -> list[Tool]:
    if not list_served_settings(settings.tool_groups):
        return []
    change = build_settings_change(settings.tool_groups)
    return [
        UpdateSettings(
            name="update_settings",
            description="Change the user's agent-skills settings. Only the settings you pass change. "
            "Use only when the user asks. A change counts after the server starts again.",
            parameters=change.model_json_schema(),
            settings=settings,
            change=change,
        )
    ]
