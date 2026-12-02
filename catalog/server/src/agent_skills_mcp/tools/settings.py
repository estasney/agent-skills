from fastmcp.server.context import Context

from agent_skills_mcp.deps import GetServerSettingsDep
from agent_skills_mcp.models.settings import SettingsReport
from agent_skills_mcp.settings import ServerSettings, load_user_settings
from agent_skills_mcp.text_tools import record_tool


@record_tool
async def get_settings(
    ctx: Context,
    settings: ServerSettings = GetServerSettingsDep,
) -> SettingsReport:
    """Return the user's agent-skills settings and the file that holds them."""
    return SettingsReport(
        settings_file=str(settings.settings_file),
        data_dir=str(settings.data_dir),
        settings=load_user_settings(settings.settings_file),
    )


SETTINGS_TOOLS = [get_settings]
