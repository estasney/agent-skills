from agent_skills_mcp.atlas.variables import find_atlas_database
from agent_skills_mcp.models.reports import SettingsReport, UsedSettings
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ServerSettings, ToolGroup
from agent_skills_mcp.user_settings.find import find_settings_file, find_user_settings
from agent_skills_mcp.user_settings.groups import list_served_settings
from agent_skills_mcp.vexicon.paths import build_vexicon_paths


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
