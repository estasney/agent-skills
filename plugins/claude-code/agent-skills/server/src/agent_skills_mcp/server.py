from fastmcp import FastMCP

from agent_skills_mcp.deps import server_lifespan
from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.settings import ServerSettings, get_server_settings, load_user_settings
from agent_skills_mcp.tools import TOOLS
from agent_skills_mcp.vexicon import vexicon_paths, vexicon_proxy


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
    user_settings = load_user_settings(settings.settings_file)
    if user_settings.vexicon and settings.vexicon_requirement:
        paths = vexicon_paths(settings)
        mcp.mount(vexicon_proxy(settings.vexicon_requirement, paths, user_settings), namespace="vexicon")
    return mcp


def main() -> None:
    build_server(get_server_settings()).run(transport="stdio", show_banner=False)
