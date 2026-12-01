"""Vexicon, the knowledge store, mounted under this server through a proxy.

Vexicon runs in its own process from its own locked environment (`<plugin>/vexicon`),
so its dependencies stay out of this server. It loads embedding models on first use.
"""

import os
from pathlib import Path

from fastmcp.server import create_proxy
from fastmcp.server.providers.proxy import FastMCPProxy
from agent_skills_mcp.settings import Settings, VexiconPaths


def vexicon_paths(data_dir: Path) -> VexiconPaths:
    """Locate the vexicon environment beside this server and its databases in the shared data directory."""
    plugin_root = Path(__file__).resolve().parents[3]
    return VexiconPaths(
        project=str(plugin_root / "vexicon"),
        chroma=str(data_dir / "vexicon" / "chroma"),
        index_db=str(data_dir / "vexicon" / "hybrid.db"),
    )


def vexicon_proxy(paths: VexiconPaths, settings: Settings) -> FastMCPProxy:
    """Proxy to a vexicon process. The process starts when a client first lists or calls its tools."""
    Path(paths.index_db).parent.mkdir(parents=True, exist_ok=True)
    return create_proxy(
        {
            "mcpServers": {
                "vexicon": {
                    "command": "uv",
                    "args": [
                        "run",
                        "--project",
                        paths.project,
                        "--frozen",
                        "--no-dev",
                        "--no-python-downloads",
                        "vexicon",
                    ],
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
