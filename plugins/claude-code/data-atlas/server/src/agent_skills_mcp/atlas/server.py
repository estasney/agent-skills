from asyncio import Lock
from collections.abc import AsyncGenerator

from fastmcp import FastMCP
from fastmcp.server.lifespan import lifespan
from sqlalchemy.orm import sessionmaker

from agent_skills_mcp.atlas import tools
from agent_skills_mcp.atlas.settings import Settings


def build_atlas_server(settings: Settings) -> FastMCP:
    """Make what lives as long as the server: the settings, the engine with its sessions, and the write lock."""

    @lifespan
    async def run(server: object) -> AsyncGenerator[dict[str, object]]:
        engine = settings.get_engine()
        yield {"settings": settings, "sessions": sessionmaker(engine), "write_lock": Lock()}
        engine.dispose()

    mcp = FastMCP("data-atlas", lifespan=run)
    for tool in (
        tools.list_inventory,
        tools.tag_inventory,
        tools.lease_range,
        tools.mark,
        tools.commit,
        tools.resolve,
        tools.revise,
        tools.count_ranges,
        tools.search_entities,
        tools.get_entities,
        tools.get_mentions,
        tools.merge_entities,
        tools.edit_entity,
    ):
        mcp.tool(tool, output_schema=None)
    return mcp
