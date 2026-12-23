from fastmcp import FastMCP
from fastmcp.utilities.logging import get_logger

from agent_skills_mcp.models.settings import VexiconSettings
from agent_skills_mcp.processes import describe_failure
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.vexicon.command import build_vexicon_command
from agent_skills_mcp.vexicon.install import check_vexicon_install, create_vexicon_folders, start_vexicon_install
from agent_skills_mcp.vexicon.paths import build_vexicon_paths
from agent_skills_mcp.vexicon.proxy import build_vexicon_proxy


def mount_vexicon(mcp: FastMCP, settings: ServerSettings, user_settings: VexiconSettings, problem: str | None) -> None:
    if not user_settings.vexicon or not settings.vexicon_requirement:
        return
    paths = build_vexicon_paths(settings)
    command = build_vexicon_command(settings.vexicon_requirement, paths, user_settings)
    create_vexicon_folders(command, paths)
    why = describe_failure("uvx", check_vexicon_install(command, settings.vexicon_check_seconds))
    if why is None:
        mcp.mount(build_vexicon_proxy(command, problem), namespace="vexicon")
    else:
        get_logger(__name__).warning("Vexicon is not installed yet. %s. The install has started.", why)
        start_vexicon_install(command)
