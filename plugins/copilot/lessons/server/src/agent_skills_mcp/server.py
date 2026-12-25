import argparse
from collections.abc import Sequence
from typing import assert_never

from fastmcp import FastMCP
from fastmcp.tools import Tool

from agent_skills_mcp.deps import build_server_lifespan
from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.settings import ServerSettings, ToolGroup
from agent_skills_mcp.tools.handoffs import HANDOFF_TOOLS
from agent_skills_mcp.tools.settings import SETTINGS_FILE_TOOLS, SETTINGS_TOOLS
from agent_skills_mcp.vexicon import (
    build_vexicon_command,
    build_vexicon_proxy,
    start_vexicon_install,
    vexicon_installed,
    vexicon_paths,
)


def build_server(settings: ServerSettings) -> FastMCP:
    store = HandoffStore(settings.data_dir / "handoffs")
    user_settings = settings.current_user_settings()
    mcp = FastMCP(
        "agent-skills",
        # TODO: write server instructions.
        instructions="",
        lifespan=build_server_lifespan(settings, store),
    )

    def add_tools(tools: Sequence[Tool]) -> None:
        for tool in tools:
            mcp.add_tool(tool.model_copy(update={"tags": {"agent-skills"}}))

    add_tools(SETTINGS_TOOLS)
    if settings.user_settings is None and settings.tool_groups & {ToolGroup.atlas, ToolGroup.vexicon}:
        add_tools(SETTINGS_FILE_TOOLS)
    for group in sorted(settings.tool_groups):
        match group:
            case ToolGroup.atlas:
                # The build copies the atlas folder only into a plugin that turns this group on.
                from agent_skills_mcp.atlas.server import build_atlas_server
                from agent_skills_mcp.atlas.settings import build_settings

                mcp.mount(build_atlas_server(build_settings(settings)), namespace="atlas")
            case ToolGroup.handoffs:
                add_tools(HANDOFF_TOOLS)
            case ToolGroup.vexicon:
                if user_settings.vexicon and settings.vexicon_requirement:
                    command = build_vexicon_command(
                        settings.vexicon_requirement, vexicon_paths(settings), user_settings
                    )
                    if vexicon_installed(command):
                        mcp.mount(build_vexicon_proxy(command), namespace="vexicon")
                    else:
                        start_vexicon_install(command)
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
