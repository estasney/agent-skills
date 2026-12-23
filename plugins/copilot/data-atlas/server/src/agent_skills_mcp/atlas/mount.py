from datetime import UTC, datetime
from functools import partial

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from agent_skills_mcp.atlas.mcp import build_atlas_server
from agent_skills_mcp.atlas.settings import RangeSearchSettings, load_settings
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.user_settings.errors import BadSettings
from agent_skills_mcp.user_settings.find import find_atlas_database, find_user_settings


def require_user_settings(settings: ServerSettings) -> UserSettings:
    try:
        return find_user_settings(settings)
    except (OSError, BadSettings) as error:
        raise ToolError(
            f"Data Atlas has no settings to run with. {error}\nCorrect the file with update_settings, then call again."
        ) from error


def read_atlas_settings(settings: ServerSettings) -> RangeSearchSettings:
    user_settings = require_user_settings(settings)
    return load_settings(
        RangeSearchSettings,
        database=find_atlas_database(settings, user_settings),
        range_max=user_settings.atlas_range_max,
        lease_seconds=user_settings.atlas_lease_seconds,
        trigram_threshold=user_settings.atlas_trigram_threshold,
    )


def mount_atlas(mcp: FastMCP, settings: ServerSettings) -> None:
    mcp.mount(build_atlas_server(partial(read_atlas_settings, settings), partial(datetime.now, UTC)), namespace="atlas")
