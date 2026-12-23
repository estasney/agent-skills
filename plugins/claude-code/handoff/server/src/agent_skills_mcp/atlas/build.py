from fastmcp.server.providers import Provider

from agent_skills_mcp.atlas.command import build_atlas_command
from agent_skills_mcp.atlas.install import AtlasInstaller
from agent_skills_mcp.atlas.obstacle import Obstacle
from agent_skills_mcp.atlas.provider import AtlasProvider
from agent_skills_mcp.atlas.standin import StandInProvider
from agent_skills_mcp.atlas.variables import build_atlas_variables
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.user_settings.find import find_user_settings


def build_atlas_provider(settings: ServerSettings) -> Provider:
    if settings.atlas_dir is None:
        return StandInProvider(
            Obstacle("Data Atlas cannot start. This server was started without --atlas-dir. Install the plugin again.")
        )
    return AtlasProvider(
        build_atlas_command(settings.atlas_dir),
        lambda: build_atlas_variables(settings, find_user_settings(settings)),
        AtlasInstaller(
            settings.atlas_dir, settings.data_dir / settings.atlas_install_log, settings.atlas_check_seconds
        ),
        settings.atlas_start_seconds,
    )
