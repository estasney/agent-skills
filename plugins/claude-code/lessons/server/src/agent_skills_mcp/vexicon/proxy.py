import mcp.types as mt
from fastmcp.server import create_proxy
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.server.providers.proxy import FastMCPProxy
from fastmcp.tools import ToolResult

from agent_skills_mcp.uv_commands import build_uvx
from agent_skills_mcp.vexicon.command import VexiconCommand


class RefuseCalls(Middleware):
    def __init__(self, problem: str) -> None:
        self.problem = problem

    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        return ToolResult(
            content=f"Vexicon has no settings to run with. The server found this problem when it started.\n"
            f"{self.problem}\n"
            "Correct the file with update_settings, then restart the session.",
            is_error=True,
        )


def build_vexicon_proxy(command: VexiconCommand, problem: str | None) -> FastMCPProxy:
    """Starts on first list or call."""
    program, *args = build_uvx(command.requirement, ["vexicon"], offline=False)
    return create_proxy(
        {"mcpServers": {"vexicon": {"command": program, "args": args, "env": dict(command.env)}}},
        name="vexicon",
        middleware=[] if problem is None else [RefuseCalls(problem)],
    )
