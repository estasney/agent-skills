from contextlib import suppress
from pathlib import Path

from agent_skills_mcp.models.vexicon import VexiconPaths
from agent_skills_mcp.processes import Outcome, run_command, start_detached_command
from agent_skills_mcp.uv_commands import build_uvx
from agent_skills_mcp.vexicon.command import VexiconCommand
from agent_skills_mcp.vexicon.paths import find_hub_cache


def create_vexicon_folders(command: VexiconCommand, paths: VexiconPaths) -> None:
    Path(paths.index_db).parent.mkdir(parents=True, exist_ok=True)
    with suppress(OSError):
        find_hub_cache(command.env).mkdir(parents=True, exist_ok=True)


def build_install_check(command: VexiconCommand, *, offline: bool) -> list[str]:
    return build_uvx(command.requirement, ["python", "-c", "pass"], offline=offline)


def check_vexicon_install(command: VexiconCommand, seconds: float) -> Outcome:
    return run_command(build_install_check(command, offline=True), seconds, command.env)


def start_vexicon_install(command: VexiconCommand) -> None:
    with suppress(OSError):
        start_detached_command(build_install_check(command, offline=False), command.env)
