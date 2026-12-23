from fastmcp.exceptions import ToolError
from fastmcp.server.context import Context

from agent_skills_mcp.deps import GetServerSettingsDep
from agent_skills_mcp.models.reports import SettingsReport
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.text_tools import build_record_tool
from agent_skills_mcp.user_settings.errors import BadSettings
from agent_skills_mcp.user_settings.report import build_settings_report


@build_record_tool
async def get_settings(
    ctx: Context,
    settings: ServerSettings = GetServerSettingsDep,
) -> SettingsReport:
    """Return the user's agent-skills settings, the file that holds them, the vexicon paths and the Data Atlas database."""
    try:
        return build_settings_report(settings)
    except (OSError, BadSettings) as error:
        raise ToolError(str(error)) from error


SETTINGS_TOOLS = [get_settings]
