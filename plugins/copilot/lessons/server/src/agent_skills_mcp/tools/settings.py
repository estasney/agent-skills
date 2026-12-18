from fastmcp.server.context import Context

from agent_skills_mcp.atlas.proxy import atlas_database
from agent_skills_mcp.deps import GetServerSettingsDep
from agent_skills_mcp.models.settings import SettingsReport
from agent_skills_mcp.settings import ServerSettings, load_user_settings
from agent_skills_mcp.text_tools import record_tool
from agent_skills_mcp.vexicon import vexicon_paths


@record_tool
async def get_settings(
    ctx: Context,
    settings: ServerSettings = GetServerSettingsDep,
) -> SettingsReport:
    """Return the user's agent-skills settings, the file that holds them, the vexicon paths and the Data Atlas database."""
    user_settings = load_user_settings(settings.settings_file)
    return SettingsReport(
        settings_file=str(settings.settings_file),
        data_dir=str(settings.data_dir),
        settings=user_settings,
        vexicon=vexicon_paths(settings),
        atlas_database=str(atlas_database(settings, user_settings)),
    )


SETTINGS_TOOLS = [get_settings]
