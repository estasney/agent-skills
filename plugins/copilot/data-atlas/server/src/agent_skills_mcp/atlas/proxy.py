import os
from pathlib import Path

from fastmcp.mcp_config import MCPConfig, StdioMCPServer
from fastmcp.server import create_proxy
from fastmcp.server.providers.proxy import FastMCPProxy

from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ServerSettings


def bundled() -> Path:
    return Path(__file__).resolve().parents[3] / "atlas" / "data-atlas"


def atlas_database(settings: ServerSettings, user_settings: UserSettings) -> Path:
    match user_settings.atlas_database:
        case str() as chosen:
            return settings.data_dir / Path(chosen).expanduser()
        case None:
            return settings.data_dir / "data-atlas.sqlite3"


def atlas_command(settings: ServerSettings) -> list[str] | None:
    match settings.atlas_dir or bundled():
        case Path() as root if (root / "pyproject.toml").is_file():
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
        case _:
            return None


def atlas_config(command: list[str], database: Path) -> MCPConfig:
    return MCPConfig(
        mcpServers={
            "atlas": StdioMCPServer(
                command=command[0], args=command[1:], env={**os.environ, "DATA_ATLAS_DATABASE": str(database)}
            )
        }
    )


def build_atlas_proxy(command: list[str], database: Path) -> FastMCPProxy:
    return create_proxy(atlas_config(command, database), name="atlas")
