from contextlib import suppress
from pathlib import Path

from agent_skills_mcp.models.settings import VexiconPaths
from agent_skills_mcp.processes import Outcome, run_command, start_command
from agent_skills_mcp.uv_commands import build_empty_program, build_uvx
from agent_skills_mcp.vexicon.command import VexiconCommand
from agent_skills_mcp.vexicon.paths import find_hub_cache


def create_vexicon_folders(command: VexiconCommand, paths: VexiconPaths) -> None:
    """Creates the data directory and the hub cache, which vexicon 0.7.2 needs before its first download."""
    Path(paths.index_db).parent.mkdir(parents=True, exist_ok=True)
    # Without the cache folder, vexicon still starts. Only its model download fails.
    with suppress(OSError):
        find_hub_cache(command.env).mkdir(parents=True, exist_ok=True)


def check_vexicon_install(command: VexiconCommand, seconds: float) -> Outcome:
    return run_command(build_uvx(command.requirement, build_empty_program(), offline=True), seconds, command.env)


def start_vexicon_install(command: VexiconCommand) -> None:
    with suppress(OSError):
        start_command(build_uvx(command.requirement, build_empty_program(), offline=False), command.env)
