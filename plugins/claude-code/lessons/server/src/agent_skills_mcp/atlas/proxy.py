import os
from pathlib import Path

from fastmcp.mcp_config import MCPConfig, StdioMCPServer
from fastmcp.server import create_proxy
from fastmcp.server.providers.proxy import FastMCPProxy

from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ServerSettings


def atlas_root(settings: ServerSettings) -> Path:
    return settings.atlas_dir or Path(__file__).resolve().parents[3] / "atlas" / "data-atlas"


def atlas_database(settings: ServerSettings, user_settings: UserSettings) -> Path:
    match user_settings.atlas_database:
        case str() as chosen:
            return settings.data_dir / Path(chosen).expanduser()
        case None:
            return settings.data_dir / "data-atlas.sqlite3"


def atlas_variables(settings: ServerSettings, user_settings: UserSettings) -> dict[str, str]:
    return {
        "DATA_ATLAS_DATABASE": str(atlas_database(settings, user_settings)),
        "DATA_ATLAS_RANGE_MAX": str(user_settings.atlas_range_max),
        "DATA_ATLAS_LEASE_SECONDS": str(user_settings.atlas_lease_seconds),
        "DATA_ATLAS_TRIGRAM_THRESHOLD": str(user_settings.atlas_trigram_threshold),
    }


def atlas_command(root: Path) -> list[str]:
    return [
        "uv",
        "run",
        "--directory",
        str(root),
        "--frozen",
        "--no-dev",
        "--no-python-downloads",
        "data-atlas-mcp",
    ]


def atlas_config(command: list[str], variables: dict[str, str]) -> MCPConfig:
    return MCPConfig(
        mcpServers={"atlas": StdioMCPServer(command=command[0], args=command[1:], env={**os.environ, **variables})}
    )


def build_atlas_proxy(command: list[str], variables: dict[str, str]) -> FastMCPProxy:
    return create_proxy(atlas_config(command, variables), name="atlas")
