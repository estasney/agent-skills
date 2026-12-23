from pathlib import Path

from agent_skills_mcp.models.base import UnknownHome, expand_home
from agent_skills_mcp.models.settings import AtlasSettings, UserSettings, describe_atlas_database
from agent_skills_mcp.problems import Problem, Problems, format_value
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.user_settings.load import load_user_settings


def find_settings_file(settings: ServerSettings) -> Path:
    return settings.data_dir / settings.settings_file


def find_atlas_database(settings: ServerSettings, user_settings: AtlasSettings) -> Path:
    try:
        return settings.data_dir / expand_home(Path(user_settings.atlas_database))
    except UnknownHome as error:
        raise Problems(
            [
                Problem(
                    name="atlas_database",
                    sent=format_value(user_settings.atlas_database),
                    wrong=str(error),
                    accepted=describe_atlas_database(),
                )
            ]
        ) from error


def find_user_settings(settings: ServerSettings) -> UserSettings:
    return settings.user_settings or load_user_settings(find_settings_file(settings), settings.tool_groups)
