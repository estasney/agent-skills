from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools import FunctionTool, ToolResult
from pydantic import Field, JsonValue, TypeAdapter

from agent_skills_mcp.atlas import commands
from agent_skills_mcp.atlas.chunks import RangeId
from agent_skills_mcp.atlas.committing import Committed
from agent_skills_mcp.atlas.counting import Counts
from agent_skills_mcp.atlas.decisions import Decided, Decision, Resolved
from agent_skills_mcp.atlas.inventory import Row
from agent_skills_mcp.atlas.leasing import Leased
from agent_skills_mcp.atlas.lookup import Found, Mentioned
from agent_skills_mcp.atlas.marking import Item
from agent_skills_mcp.atlas.names import Text
from agent_skills_mcp.atlas.records import EntityId, ItemId
from agent_skills_mcp.atlas.refusals import list_problems
from agent_skills_mcp.atlas.search import Hit
from agent_skills_mcp.atlas.settings import RangeSearchSettings
from agent_skills_mcp.atlas.tagging import Checked, Tag
from agent_skills_mcp.atlas.tools import ToolText, describe_parameters, read_tool_texts
from agent_skills_mcp.atlas.trimming import Lean
from agent_skills_mcp.problems import Problems
from agent_skills_mcp.schema import compact_schema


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


class AtlasTools:
    def __init__(self, read_settings: Callable[[], RangeSearchSettings]) -> None:
        self.read_settings = read_settings

    def list_inventory(self, location: str) -> list[Row]:
        return commands.survey(self.read_settings(), Path(location))

    def tag_inventory(self, location: str, tags: list[Tag]) -> Checked:
        return commands.tag(self.read_settings(), Path(location), tags)

    def lease_range(self) -> Leased:
        return commands.lease_range(self.read_settings())

    def mark_range(self, range: RangeId, directives: list[str]) -> list[Item]:
        return commands.mark(self.read_settings(), range, directives)

    def commit_range(self, range: RangeId) -> Committed:
        return commands.commit(self.read_settings(), range)

    def resolve_range(self, range: RangeId, decisions: list[Decision]) -> Resolved:
        return commands.resolve(self.read_settings(), range, decisions)

    def revise_decisions(self, decisions: list[Decision]) -> list[Decided]:
        return commands.revise(self.read_settings(), decisions)

    def count_ranges(self) -> Counts:
        return commands.count_ranges(self.read_settings())

    def get_entities(self, entities: list[EntityId]) -> list[Found]:
        return commands.read_entities(self.read_settings(), entities)

    def search_entities(self, search: Text) -> list[Hit]:
        return commands.search(self.read_settings(), search)

    def get_mentions(self, entities: list[EntityId]) -> list[Mentioned]:
        return commands.find_mentions(self.read_settings(), entities)

    def merge_entities(self, entities: Annotated[list[ItemId], Field(min_length=2)]) -> Found:
        return commands.merge(self.read_settings(), entities)

    def edit_entity(
        self,
        entity: ItemId,
        label: Text | None = None,
        description: Text | None = None,
        aliases: list[Text] | None = None,
    ) -> Found:
        return commands.edit(self.read_settings(), entity, label, description, aliases)


def build_tool(name: str, function: Callable[..., object], text: ToolText) -> FunctionTool:
    made = AtlasTool.from_function(function, name=name, description=text.description, output_schema=None)
    schema = compact_schema(TypeAdapter(JsonValue).validate_python(made.parameters))
    return made.model_copy(update={"parameters": describe_parameters(schema, text.parameters)})


def build_atlas_server(read_settings: Callable[[], RangeSearchSettings]) -> FastMCP:
    mcp = FastMCP("data-atlas", middleware=[Lean()])
    texts = read_tool_texts()
    tools = AtlasTools(read_settings)
    for name, function in (
        ("inventory_list", tools.list_inventory),
        ("inventory_tag", tools.tag_inventory),
        ("lease_range", tools.lease_range),
        ("mark", tools.mark_range),
        ("resolve", tools.resolve_range),
        ("commit", tools.commit_range),
        ("revise", tools.revise_decisions),
        ("status", tools.count_ranges),
        ("get_entities", tools.get_entities),
        ("search_entities", tools.search_entities),
        ("get_mentions", tools.get_mentions),
        ("merge_entities", tools.merge_entities),
        ("edit_entity", tools.edit_entity),
    ):
        mcp.add_tool(build_tool(name, function, texts.find_tool(name)))
    return mcp
