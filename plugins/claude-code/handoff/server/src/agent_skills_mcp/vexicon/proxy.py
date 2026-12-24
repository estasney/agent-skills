from fastmcp.server import create_proxy
from fastmcp.server.providers.proxy import FastMCPProxy

from agent_skills_mcp.uv_commands import build_uvx
from agent_skills_mcp.vexicon.command import VexiconCommand


def build_vexicon_proxy(command: VexiconCommand) -> FastMCPProxy:
    program, *args = build_uvx(command.requirement, ["vexicon"], offline=False)
    return create_proxy(
        {"mcpServers": {"vexicon": {"command": program, "args": args, "env": dict(command.env)}}}, name="vexicon"
    )
