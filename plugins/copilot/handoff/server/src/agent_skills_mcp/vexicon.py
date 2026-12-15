import os
import subprocess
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
    requirement: str
    env: Mapping[str, str]

    def uvx(self, *options: str, run: tuple[str, ...] = ("vexicon",)) -> list[str]:
        return ["uvx", *options, "--from", self.requirement, *run]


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
    return VexiconCommand(requirement=requirement, env=env)


INSTALL_ONLY = ("python", "-c", "pass")


def vexicon_installed(command: VexiconCommand) -> bool:
    try:
        result = subprocess.run(
            command.uvx("--offline", run=INSTALL_ONLY),
            check=False,
            env=command.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def start_vexicon_install(command: VexiconCommand) -> None:
    """Runs apart from any request, so a client that cancels a slow `tools/list` does not stop the download."""
    with suppress(OSError):
        subprocess.Popen(
            command.uvx(run=INSTALL_ONLY),
            env=command.env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def build_vexicon_proxy(command: VexiconCommand) -> FastMCPProxy:
    """Starts on first list or call."""
    executable, *args = command.uvx()
    return create_proxy(
        {"mcpServers": {"vexicon": {"command": executable, "args": args, "env": dict(command.env)}}},
        name="vexicon",
    )
