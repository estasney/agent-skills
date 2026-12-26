from collections.abc import AsyncGenerator

from fastmcp import FastMCP
from fastmcp.server.lifespan import lifespan

from agent_skills_mcp.atlas import tools
from agent_skills_mcp.atlas.sessions import get_sessionmaker


def build_atlas_server() -> FastMCP:
    """The server owns no state. Its start opens the database, so a database that cannot be opened stops it."""

    @lifespan
    async def run(server: object) -> AsyncGenerator[dict[str, object]]:
        get_sessionmaker()
        yield {}

    mcp = FastMCP("data-atlas", lifespan=run)
    for tool in (
        tools.list_inventory,
        tools.tag_inventory,
        tools.list_ranges,
        tools.read_range,
        tools.mark,
        tools.commit,
        tools.resolve,
        tools.revise,
        tools.search_entities,
        tools.get_entities,
        tools.get_mentions,
        tools.merge_entities,
        tools.edit_entity,
    ):
        mcp.tool(tool, output_schema=None)
    return mcp
