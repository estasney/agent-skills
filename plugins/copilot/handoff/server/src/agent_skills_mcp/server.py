import argparse
from collections.abc import Sequence
from typing import assert_never

from fastmcp import FastMCP
from fastmcp.tools import Tool

from agent_skills_mcp.deps import build_server_lifespan
from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.instructions import build_instructions
from agent_skills_mcp.settings import ServerSettings, ToolGroup
from agent_skills_mcp.tools.handoffs import HANDOFF_TOOLS
from agent_skills_mcp.tools.settings import SETTINGS_FILE_TOOLS, SETTINGS_TOOLS
from agent_skills_mcp.vexicon import build_vexicon_command, build_vexicon_proxy, vexicon_paths


def build_server(settings: ServerSettings) -> FastMCP:
    store = HandoffStore(settings.data_dir / "handoffs")
    user_settings = settings.current_user_settings()
    vexicon_mounted = (
        ToolGroup.vexicon in settings.tool_groups and user_settings.vexicon and settings.vexicon_requirement is not None
    )
    mcp = FastMCP(
        "agent-skills",
        instructions=build_instructions(
            settings.tool_groups,
            vexicon_mounted=vexicon_mounted,
            settings_from_harness=settings.user_settings is not None,
        ),
        lifespan=build_server_lifespan(settings, store),
    )

    def add_tools(tools: Sequence[Tool]) -> None:
        for tool in tools:
            mcp.add_tool(tool.model_copy(update={"tags": {"agent-skills"}}))

    add_tools(SETTINGS_TOOLS)
    for group in sorted(settings.tool_groups):
        match group:
            case ToolGroup.handoffs:
                add_tools(HANDOFF_TOOLS)
            case ToolGroup.vexicon:
                # A harness that passes the settings also lets the user change them there.
                if settings.user_settings is None:
                    add_tools(SETTINGS_FILE_TOOLS)
                if vexicon_mounted and settings.vexicon_requirement:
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
