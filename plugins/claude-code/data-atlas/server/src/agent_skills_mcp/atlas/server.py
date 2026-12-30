from collections.abc import AsyncGenerator

from fastmcp import FastMCP
from fastmcp.server.lifespan import lifespan

from agent_skills_mcp.atlas.argument_errors.middleware import RewritePydanticErrors
from agent_skills_mcp.atlas.sessions import get_engine
from agent_skills_mcp.atlas.settings import migrate_database
from agent_skills_mcp.atlas.tools.edits import edit_entity, merge_entities
from agent_skills_mcp.atlas.tools.entities import (
    create_entities,
    get_entities,
    get_mentions,
    search_entities,
)
from agent_skills_mcp.atlas.tools.inventory import ingest_location
from agent_skills_mcp.atlas.tools.marks import mark_range
from agent_skills_mcp.atlas.tools.ranges import list_pending_ranges, read_range
from agent_skills_mcp.atlas.tools.resolutions import list_unresolved_mentions, resolve_mentions, revise_resolutions


def build_atlas_server() -> FastMCP:

    @lifespan
    async def run(server: object) -> AsyncGenerator[dict[str, object]]:
        migrate_database(get_engine())
        yield {}

    mcp = FastMCP("data-atlas", lifespan=run)
    for tool in (
        ingest_location,
        list_pending_ranges,
        read_range,
        mark_range,
        list_unresolved_mentions,
        create_entities,
        resolve_mentions,
        revise_resolutions,
        search_entities,
        get_entities,
        get_mentions,
        merge_entities,
        edit_entity,
    ):
        mcp.tool(tool, output_schema=None)
    mcp.add_middleware(RewritePydanticErrors(mcp))
    return mcp
