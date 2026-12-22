import argparse
from collections.abc import Sequence
from typing import assert_never

from fastmcp import FastMCP
from fastmcp.tools import Tool

from agent_skills_mcp.atlas.provider import build_atlas_provider
from agent_skills_mcp.deps import build_server_lifespan
from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.plain_errors import PlainErrors
from agent_skills_mcp.settings import BadSettings, ServerSettings, ToolGroup
from agent_skills_mcp.tools.handoffs import HANDOFF_TOOLS
from agent_skills_mcp.tools.settings import SETTINGS_TOOLS, settings_file_tools
from agent_skills_mcp.vexicon import (
    build_vexicon_command,
    build_vexicon_proxy,
    start_vexicon_install,
    vexicon_installed,
    vexicon_paths,
)


def read_user_settings(settings: ServerSettings) -> tuple[UserSettings, str | None]:
    try:
        return settings.current_user_settings(), None
    except (OSError, BadSettings) as error:
        return UserSettings(), str(error)


def build_server(settings: ServerSettings) -> FastMCP:
    store = HandoffStore(settings.data_dir / "handoffs")
    user_settings, problem = read_user_settings(settings)
    mcp = FastMCP(
        "agent-skills",
        # TODO: write server instructions.
        instructions="",
        lifespan=build_server_lifespan(settings, store),
        middleware=[PlainErrors()],
    )

    def add_tools(tools: Sequence[Tool]) -> None:
        for tool in tools:
            mcp.add_tool(tool.model_copy(update={"tags": {"agent-skills"}}))

    add_tools(SETTINGS_TOOLS)
    if settings.user_settings is None:
        add_tools(settings_file_tools(settings.tool_groups))
    for group in sorted(settings.tool_groups):
        match group:
            case ToolGroup.atlas:
                mcp.add_provider(build_atlas_provider(settings), namespace="atlas")
            case ToolGroup.handoffs:
                add_tools(HANDOFF_TOOLS)
            case ToolGroup.vexicon:
                if user_settings.vexicon and settings.vexicon_requirement:
                    command = build_vexicon_command(
                        settings.vexicon_requirement, vexicon_paths(settings), user_settings
                    )
                    if vexicon_installed(command):
                        mcp.mount(build_vexicon_proxy(command, problem), namespace="vexicon")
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
