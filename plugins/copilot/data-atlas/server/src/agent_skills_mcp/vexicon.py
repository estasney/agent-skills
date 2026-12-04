import os
from collections.abc import Mapping
from contextlib import suppress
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


def find_hub_cache(env: Mapping[str, str]) -> Path:
    """The Hugging Face hub cache, as huggingface_hub resolves it."""
    if cache := env.get("HF_HUB_CACHE"):
        return Path(cache).expanduser()
    if home := env.get("HF_HOME"):
        return Path(home).expanduser() / "hub"
    if cache_home := env.get("XDG_CACHE_HOME"):
        return Path(cache_home).expanduser() / "huggingface" / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"


def build_vexicon_command(requirement: str, paths: VexiconPaths, settings: UserSettings) -> VexiconCommand:
    """Creates the data directory and the hub cache, which vexicon 0.7.2 needs before its first download."""
    Path(paths.index_db).parent.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "ORT_DISABLE_TELEMETRY": "1",
        "VEXICON_PERSISTENT_PATH": paths.chroma,
        "VEXICON_INDEX_DB_PATH": paths.index_db,
        "VEXICON_DEVICE": settings.device,
    }
    # Without it, vexicon still starts; only its model download fails.
    with suppress(OSError):
        find_hub_cache(env).mkdir(parents=True, exist_ok=True)
    return VexiconCommand(command="uvx", args=("--from", requirement, "vexicon"), env=env)


def build_vexicon_proxy(command: VexiconCommand) -> FastMCPProxy:
    """Starts on first list or call."""
    return create_proxy(
        {"mcpServers": {"vexicon": {"command": command.command, "args": list(command.args), "env": dict(command.env)}}},
        name="vexicon",
    )
