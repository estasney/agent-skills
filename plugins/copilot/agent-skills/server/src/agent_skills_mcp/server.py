from fastmcp import FastMCP

from agent_skills_mcp.deps import server_lifespan
from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.settings import ServerSettings, get_server_settings
from agent_skills_mcp.tools import TOOLS


def build_server(settings: ServerSettings) -> FastMCP:
    store = HandoffStore(settings.data_dir / "handoffs")
    mcp = FastMCP(
        "agent-skills",
        # TODO: write server instructions.
        instructions="",
        lifespan=server_lifespan(settings, store),
    )
    for tool in TOOLS:
        mcp.add_tool(tool.model_copy(update={"tags": {"agent-skills"}}))
    return mcp


def main() -> None:
    build_server(get_server_settings()).run(transport="stdio", show_banner=False)
