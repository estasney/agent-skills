import os
from collections.abc import Mapping, Sequence
from pathlib import Path

from fastmcp.mcp_config import MCPConfig, StdioMCPServer
from fastmcp.server import create_proxy
from fastmcp.server.providers.proxy import FastMCPProxy

from agent_skills_mcp.uv_commands import build_uv_run


def build_atlas_command(root: Path) -> list[str]:
    return build_uv_run(root, ["data-atlas-mcp"], offline=False)


def build_atlas_proxy(command: Sequence[str], variables: Mapping[str, str]) -> FastMCPProxy:
    program, *args = command
    server = StdioMCPServer(command=program, args=args, env={**os.environ, **variables})
    return create_proxy(MCPConfig(mcpServers={"atlas": server}), name="atlas")
