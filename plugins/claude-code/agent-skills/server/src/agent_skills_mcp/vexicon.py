import os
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


def vexicon_proxy(requirement: str, paths: VexiconPaths, settings: UserSettings) -> FastMCPProxy:
    """Proxy to a vexicon process. The process starts when a client first lists or calls its tools."""
    Path(paths.index_db).parent.mkdir(parents=True, exist_ok=True)
    return create_proxy(
        {
            "mcpServers": {
                "vexicon": {
                    "command": "uvx",
                    "args": ["--from", requirement, "vexicon"],
                    "env": {
                        **os.environ,
                        "ORT_DISABLE_TELEMETRY": "1",
                        "VEXICON_PERSISTENT_PATH": paths.chroma,
                        "VEXICON_INDEX_DB_PATH": paths.index_db,
                        "VEXICON_DEVICE": settings.device,
                    },
                }
            }
        },
        name="vexicon",
    )
