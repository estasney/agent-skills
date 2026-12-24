from pathlib import Path

from agent_skills_mcp.models.settings import AtlasSettings, UserSettings
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.user_settings.load import load_user_settings


def find_settings_file(settings: ServerSettings) -> Path:
    return settings.data_dir / settings.settings_file


def find_atlas_database(settings: ServerSettings, user_settings: AtlasSettings) -> Path:
    return (settings.data_dir / Path(user_settings.atlas_database).expanduser()).resolve()


def find_user_settings(settings: ServerSettings) -> UserSettings:
    return settings.user_settings or load_user_settings(find_settings_file(settings), settings.tool_groups)
