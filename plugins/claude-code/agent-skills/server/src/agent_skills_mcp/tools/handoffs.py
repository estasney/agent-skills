from typing import Annotated

from fastmcp.server.context import Context
from fastmcp.tools import ToolResult
from pydantic import Field

from agent_skills_mcp.deps import GetStoreDep
from agent_skills_mcp.handoffs import HandoffStore
from agent_skills_mcp.models.base import HandoffSlug, ProjectDir
from agent_skills_mcp.models.handoffs import HandoffSummary
from agent_skills_mcp.models.names import HandoffName
from agent_skills_mcp.text_tools import plain_tool, table_tool


@table_tool
async def list_handoffs(
    project_dir: ProjectDir,
    ctx: Context,
    query: Annotated[str | None, Field(description="Keep only handoffs whose name or text holds this.")] = None,
    store: HandoffStore = GetStoreDep,
) -> list[HandoffSummary]:
    """List the project's handoff notes, newest first."""
    return store.list_handoffs(project_dir, query)


@plain_tool
async def save_handoff(
    project_dir: ProjectDir,
    slug: HandoffSlug,
    content: Annotated[str, Field(description="The full handoff note in Markdown.")],
    ctx: Context,
    store: HandoffStore = GetStoreDep,
) -> ToolResult:
    """Save a new handoff note for the project."""
    try:
        path = store.save_handoff(project_dir, slug, content)
    except OSError as error:
        return ToolResult(content=f"Could not save the handoff: {error}", is_error=True)
    return ToolResult(content=f"Saved handoff {path.stem} to {path}")


@plain_tool
async def read_handoff(
    project_dir: ProjectDir,
    name: HandoffName,
    ctx: Context,
    store: HandoffStore = GetStoreDep,
) -> ToolResult:
    """Return the text of one handoff note."""
    try:
        return ToolResult(content=store.read_handoff(project_dir, name))
    except FileNotFoundError:
        return ToolResult(content=f"No handoff named {name!r} in this project.", is_error=True)
    except (OSError, UnicodeDecodeError) as error:
        return ToolResult(content=f"Could not read handoff {name!r}: {error}", is_error=True)


HANDOFF_TOOLS = [
    list_handoffs,
    save_handoff,
    read_handoff,
]
