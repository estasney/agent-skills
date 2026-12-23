from pathlib import Path

from agent_skills_mcp.models.settings import AtlasSettings
from agent_skills_mcp.settings import ServerSettings


def find_atlas_database(settings: ServerSettings, user_settings: AtlasSettings) -> Path:
    return settings.data_dir / Path(user_settings.atlas_database).expanduser()


def build_atlas_variables(settings: ServerSettings, user_settings: AtlasSettings) -> dict[str, str]:
    return {
        "DATA_ATLAS_DATABASE": str(find_atlas_database(settings, user_settings)),
        "DATA_ATLAS_RANGE_MAX": str(user_settings.atlas_range_max),
        "DATA_ATLAS_LEASE_SECONDS": str(user_settings.atlas_lease_seconds),
        "DATA_ATLAS_TRIGRAM_THRESHOLD": str(user_settings.atlas_trigram_threshold),
    }
