from fastmcp import FastMCP

from agent_skills_mcp.atlas.deps import build_atlas_lifespan
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tools.base import build_tool
from agent_skills_mcp.atlas.tools.entities import (
    edit_entity,
    get_entities,
    get_mentions,
    merge_entities,
    search_entities,
)
from agent_skills_mcp.atlas.tools.extraction import commit, count_ranges, lease_range, mark, resolve, revise
from agent_skills_mcp.atlas.tools.inventory import list_inventory, tag_inventory


def build_atlas_server(settings: Settings) -> FastMCP:
    mcp = FastMCP("data-atlas", lifespan=build_atlas_lifespan(settings))
    for function in (
        list_inventory,
        tag_inventory,
        lease_range,
        mark,
        resolve,
        commit,
        revise,
        count_ranges,
        get_entities,
        search_entities,
        get_mentions,
        merge_entities,
        edit_entity,
    ):
        mcp.add_tool(build_tool(function))
    return mcp
