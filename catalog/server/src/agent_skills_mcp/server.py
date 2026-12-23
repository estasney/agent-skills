import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import assert_never

from fastmcp import FastMCP
from fastmcp.tools import Tool

from agent_skills_mcp.atlas.build import build_atlas_provider
from agent_skills_mcp.deps import build_server_lifespan
from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.plain_errors import PlainErrors
from agent_skills_mcp.settings import ServerSettings, ToolGroup
from agent_skills_mcp.tools.get_settings import SETTINGS_TOOLS
from agent_skills_mcp.tools.handoffs import HANDOFF_TOOLS
from agent_skills_mcp.tools.update_settings import build_settings_file_tools
from agent_skills_mcp.user_settings.errors import BadSettings
from agent_skills_mcp.user_settings.find import find_user_settings
from agent_skills_mcp.vexicon.mount import mount_vexicon


def read_user_settings(settings: ServerSettings) -> tuple[UserSettings, str | None]:
    try:
        return find_user_settings(settings), None
    except (OSError, BadSettings) as error:
        return UserSettings(), str(error)


def add_tools(mcp: FastMCP, tools: Sequence[Tool]) -> None:
    for tool in tools:
        mcp.add_tool(tool.model_copy(update={"tags": {"agent-skills"}}))


def add_tool_group(mcp: FastMCP, group: ToolGroup, settings: ServerSettings) -> None:
    match group:
        case ToolGroup.atlas:
            mcp.add_provider(build_atlas_provider(settings), namespace="atlas")
        case ToolGroup.handoffs:
            add_tools(mcp, HANDOFF_TOOLS)
        case ToolGroup.vexicon:
            mount_vexicon(mcp, settings, *read_user_settings(settings))
        case _:
            assert_never(group)


def build_server(settings: ServerSettings) -> FastMCP:
    mcp = FastMCP(
        "agent-skills",
        # TODO: write server instructions.
        instructions="",
        lifespan=build_server_lifespan(settings, HandoffStore(settings.data_dir / settings.handoffs_dir)),
        middleware=[PlainErrors()],
    )
    add_tools(mcp, SETTINGS_TOOLS)
    if settings.user_settings is None:
        add_tools(mcp, build_settings_file_tools(settings))
    for group in sorted(settings.tool_groups):
        add_tool_group(mcp, group, settings)
    return mcp


def parse_tool_groups(text: str) -> frozenset[ToolGroup]:
    try:
        return frozenset(ToolGroup(part) for part in text.split(","))
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{error}. Choose from {', '.join(ToolGroup)}") from error


def parse_arguments() -> dict[str, object]:
    """An argument that is not given is left out, so that the environment or the default sets it."""
    parser = argparse.ArgumentParser(
        description="MCP server for the agent-skills plugins.", argument_default=argparse.SUPPRESS
    )
    for name, parse in (("tool_groups", parse_tool_groups), ("atlas_dir", Path)):
        parser.add_argument(
            f"--{name.replace('_', '-')}", type=parse, help=ServerSettings.model_fields[name].description
        )
    return vars(parser.parse_args())


def run_server() -> None:
    build_server(ServerSettings.model_validate(parse_arguments())).run(transport="stdio", show_banner=False)
