import argparse
from collections.abc import Sequence
from typing import assert_never

from fastmcp import FastMCP
from fastmcp.tools import Tool

from agent_skills_mcp.atlas.search import ThingSearch
from agent_skills_mcp.deps import EarlierKeys, build_server_lifespan
from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ServerSettings, ToolGroup, load_user_settings
from agent_skills_mcp.tools.atlas_build import ATLAS_BUILD_TOOLS
from agent_skills_mcp.tools.atlas_export import ATLAS_EXPORT_TOOLS
from agent_skills_mcp.tools.atlas_lookup import ATLAS_LOOKUP_TOOLS
from agent_skills_mcp.tools.atlas_report import ATLAS_REPORT_TOOLS
from agent_skills_mcp.tools.atlas_track import ATLAS_TRACK_TOOLS
from agent_skills_mcp.tools.handoffs import HANDOFF_TOOLS
from agent_skills_mcp.tools.settings import SETTINGS_TOOLS
from agent_skills_mcp.vexicon import build_vexicon_command, build_vexicon_proxy, vexicon_paths
from agent_skills_mcp.vexicon_search import build_vexicon_thing_search


def build_default_thing_search(settings: ServerSettings, user_settings: UserSettings) -> ThingSearch | None:
    """Vexicon process. Tools not exposed."""
    return build_vexicon_thing_search(settings, user_settings) if ToolGroup.atlas in settings.tool_groups else None


def build_server(settings: ServerSettings, thing_search: ThingSearch | None = None) -> FastMCP:
    store = HandoffStore(settings.data_dir / "handoffs")
    user_settings = load_user_settings(settings.settings_file)
    mcp = FastMCP(
        "agent-skills",
        # TODO: write server instructions.
        instructions="",
        lifespan=build_server_lifespan(
            settings,
            settings.atlas_path(user_settings),
            store,
            thing_search or build_default_thing_search(settings, user_settings),
        ),
    )

    def add_tools(tools: Sequence[Tool]) -> None:
        for tool in tools:
            mcp.add_tool(tool.model_copy(update={"tags": {"agent-skills"}}))

    add_tools(SETTINGS_TOOLS)
    for group in sorted(settings.tool_groups):
        match group:
            case ToolGroup.atlas:
                mcp.add_middleware(EarlierKeys())
                add_tools(ATLAS_BUILD_TOOLS)
                add_tools(ATLAS_LOOKUP_TOOLS)
                add_tools(ATLAS_TRACK_TOOLS)
                add_tools(ATLAS_EXPORT_TOOLS)
                add_tools(ATLAS_REPORT_TOOLS)
            case ToolGroup.handoffs:
                add_tools(HANDOFF_TOOLS)
            case ToolGroup.vexicon:
                if user_settings.vexicon and settings.vexicon_requirement:
                    command = build_vexicon_command(
                        settings.vexicon_requirement, vexicon_paths(settings), user_settings
                    )
                    mcp.mount(build_vexicon_proxy(command), namespace="vexicon")
            case _:
                assert_never(group)
    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="MCP server for the agent-skills plugins.")
    parser.add_argument(
        "--tool-groups",
        type=lambda text: frozenset(ToolGroup(part) for part in text.split(",")),
        help="comma-separated tool groups to serve: " + ", ".join(ToolGroup) + " (default: all)",
    )
    tool_groups: frozenset[ToolGroup] | None = parser.parse_args().tool_groups
    settings = ServerSettings() if tool_groups is None else ServerSettings(tool_groups=tool_groups)
    build_server(settings).run(transport="stdio", show_banner=False)
