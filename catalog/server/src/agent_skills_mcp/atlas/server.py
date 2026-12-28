from collections.abc import AsyncGenerator

from fastmcp import FastMCP
from fastmcp.server.lifespan import lifespan

from agent_skills_mcp.atlas.argument_errors.middleware import RewritePydanticErrors
from agent_skills_mcp.atlas.sessions import get_sessionmaker
from agent_skills_mcp.atlas.tools.decisions import resolve, revise
from agent_skills_mcp.atlas.tools.entities import (
    edit_entity,
    get_entities,
    get_mentions,
    merge_entities,
    search_entities,
)
from agent_skills_mcp.atlas.tools.inventory import list_inventory
from agent_skills_mcp.atlas.tools.marks import mark
from agent_skills_mcp.atlas.tools.ranges import commit, list_ranges, read_range


def build_atlas_server() -> FastMCP:
    """The server owns no state. Its start opens the database, so a database that cannot be opened stops it."""

    @lifespan
    async def run(server: object) -> AsyncGenerator[dict[str, object]]:
        get_sessionmaker()
        yield {}

    mcp = FastMCP("data-atlas", lifespan=run)
    for tool in (
        list_inventory,
        list_ranges,
        read_range,
        mark,
        commit,
        resolve,
        revise,
        search_entities,
        get_entities,
        get_mentions,
        merge_entities,
        edit_entity,
    ):
        mcp.tool(tool, output_schema=None)
    mcp.add_middleware(RewritePydanticErrors(mcp))
    return mcp
