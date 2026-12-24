from fastmcp.server.context import Context

from agent_skills_mcp.deps import GetServerSettingsDep, GetUserSettingsDep
from agent_skills_mcp.models.reports import SettingsReport
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.text_tools import build_record_tool
from agent_skills_mcp.user_settings.report import build_settings_report


@build_record_tool
async def get_settings(
    ctx: Context,
    settings: ServerSettings = GetServerSettingsDep,
    user: UserSettings = GetUserSettingsDep,
) -> SettingsReport:
    """Return the user's agent-skills settings, the file that holds them, the vexicon paths and the Data Atlas database."""
    return build_settings_report(settings, user)
