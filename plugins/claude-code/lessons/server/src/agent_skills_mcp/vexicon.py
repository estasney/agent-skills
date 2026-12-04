import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from fastmcp.server import create_proxy
from fastmcp.server.providers.proxy import FastMCPProxy

from agent_skills_mcp.models.settings import UserSettings, VexiconPaths
from agent_skills_mcp.settings import ServerSettings


def vexicon_paths(settings: ServerSettings) -> VexiconPaths:
    return VexiconPaths(
        requirement=settings.vexicon_requirement,
        chroma=str(settings.data_dir / "vexicon" / "chroma"),
        index_db=str(settings.data_dir / "vexicon" / "hybrid.db"),
    )


@dataclass(frozen=True)
class VexiconCommand:
    command: str
    args: tuple[str, ...]
    env: Mapping[str, str]


def build_vexicon_command(requirement: str, paths: VexiconPaths, settings: UserSettings) -> VexiconCommand:
    """Creates the data directory."""
    Path(paths.index_db).parent.mkdir(parents=True, exist_ok=True)
    return VexiconCommand(
        command="uvx",
        args=("--from", requirement, "vexicon"),
        env={
            **os.environ,
            "ORT_DISABLE_TELEMETRY": "1",
            "VEXICON_PERSISTENT_PATH": paths.chroma,
            "VEXICON_INDEX_DB_PATH": paths.index_db,
            "VEXICON_DEVICE": settings.device,
        },
    )


def build_vexicon_proxy(command: VexiconCommand) -> FastMCPProxy:
    """Starts on first list or call."""
    return create_proxy(
        {"mcpServers": {"vexicon": {"command": command.command, "args": list(command.args), "env": dict(command.env)}}},
        name="vexicon",
    )
