from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools import FunctionTool, ToolResult
from pydantic import Field, JsonValue, TypeAdapter

from data_atlas import commands
from data_atlas.chunks import RangeId
from data_atlas.committing import Committed
from data_atlas.counting import Counts
from data_atlas.decisions import Decided, Decision, Resolved
from data_atlas.inventory import Row
from data_atlas.leasing import Leased
from data_atlas.lookup import Found, Mentioned
from data_atlas.marking import Item
from data_atlas.names import Text
from data_atlas.problems import Problems
from data_atlas.records import EntityId, ItemId
from data_atlas.refusals import list_problems
from data_atlas.schema import compact_schema
from data_atlas.search import Hit
from data_atlas.settings import (
    DatabaseSettings,
    RangeSearchSettings,
    StoredRangeSettings,
    StoredSearchSettings,
    load_settings,
)
from data_atlas.tagging import Checked, Tag
from data_atlas.tools import ToolText, describe_parameters, read_tool_texts
from data_atlas.trimming import Lean


class AtlasTool(FunctionTool):
    async def run(self, arguments: dict[str, object]) -> ToolResult:
        try:
            return await super().run(arguments)
        except Exception as error:
            match list_problems(error, arguments, self.parameters):
                case []:
                    raise
                case found:
                    raise ToolError(str(Problems(found))) from error


def list_inventory(location: str) -> list[Row]:
    return commands.survey(load_settings(DatabaseSettings), Path(location))


def tag_inventory(location: str, tags: list[Tag]) -> Checked:
    return commands.tag(load_settings(DatabaseSettings), Path(location), tags)


def lease_range() -> Leased:
    return commands.lease_range(load_settings(RangeSearchSettings))


def mark_range(range: RangeId, directives: list[str]) -> list[Item]:
    return commands.mark(load_settings(RangeSearchSettings), range, directives)


def commit_range(range: RangeId) -> Committed:
    return commands.commit(load_settings(StoredRangeSettings), range)


def resolve_range(range: RangeId, decisions: list[Decision]) -> Resolved:
    return commands.resolve(load_settings(StoredRangeSettings), range, decisions)


def revise_decisions(decisions: list[Decision]) -> list[Decided]:
    return commands.revise(load_settings(DatabaseSettings), decisions)


def count_ranges() -> Counts:
    return commands.count_ranges(load_settings(StoredRangeSettings))


def get_entities(entities: list[EntityId]) -> list[Found]:
    return commands.read_entities(load_settings(DatabaseSettings), entities)


def search_entities(search: Text) -> list[Hit]:
    return commands.search(load_settings(StoredSearchSettings), search)


def get_mentions(entities: list[EntityId]) -> list[Mentioned]:
    return commands.find_mentions(load_settings(DatabaseSettings), entities)


def merge_entities(entities: Annotated[list[ItemId], Field(min_length=2, max_length=2)]) -> Found:
    return commands.merge(load_settings(DatabaseSettings), entities)


def edit_entity(
    entity: ItemId, label: Text | None = None, description: Text | None = None, aliases: list[Text] | None = None
) -> Found:
    return commands.edit(load_settings(DatabaseSettings), entity, label, description, aliases)


def build_tool(name: str, function: Callable[..., object], text: ToolText) -> FunctionTool:
    made = AtlasTool.from_function(function, name=name, description=text.description, output_schema=None)
    schema = compact_schema(TypeAdapter(JsonValue).validate_python(made.parameters))
    return made.model_copy(update={"parameters": describe_parameters(schema, text.parameters)})


def build_server() -> FastMCP:
    mcp = FastMCP("data-atlas", middleware=[Lean()])
    texts = read_tool_texts()
    for name, function in (
        ("inventory_list", list_inventory),
        ("inventory_tag", tag_inventory),
        ("lease_range", lease_range),
        ("mark", mark_range),
        ("resolve", resolve_range),
        ("commit", commit_range),
        ("revise", revise_decisions),
        ("status", count_ranges),
        ("get_entities", get_entities),
        ("search_entities", search_entities),
        ("get_mentions", get_mentions),
        ("merge_entities", merge_entities),
        ("edit_entity", edit_entity),
    ):
        mcp.add_tool(build_tool(name, function, texts.find_tool(name)))
    return mcp


def run_server() -> None:
    build_server().run(transport="stdio", show_banner=False)
