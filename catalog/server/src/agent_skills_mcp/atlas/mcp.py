from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools import FunctionTool, ToolResult
from pydantic import Field, JsonValue, TypeAdapter

from agent_skills_mcp.atlas.chunks import RangeId
from agent_skills_mcp.atlas.committing import Committed
from agent_skills_mcp.atlas.correcting import check_revision
from agent_skills_mcp.atlas.counting import Counts
from agent_skills_mcp.atlas.decisions import Decided, Decision, Resolved
from agent_skills_mcp.atlas.leasing import Leased
from agent_skills_mcp.atlas.listing import list_entries, resolve_location
from agent_skills_mcp.atlas.lookup import Found, Mentioned, require_lines
from agent_skills_mcp.atlas.marking import Item
from agent_skills_mcp.atlas.names import Text
from agent_skills_mcp.atlas.opening import open_atlas, open_existing_atlas, read_atlas, write_atlas
from agent_skills_mcp.atlas.records import EntityId, ItemId
from agent_skills_mcp.atlas.refusals import list_problems
from agent_skills_mcp.atlas.search import Hit
from agent_skills_mcp.atlas.settings import RangeSearchSettings
from agent_skills_mcp.atlas.surveying import Survey
from agent_skills_mcp.atlas.tagging import Checked, Tag
from agent_skills_mcp.atlas.tools import ToolText, describe_parameters, read_tool_texts
from agent_skills_mcp.atlas.trimming import Lean
from agent_skills_mcp.atlas.upgrading import fill_lines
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
    def __init__(self, read_settings: Callable[[], RangeSearchSettings], read_time: Callable[[], datetime]) -> None:
        self.read_settings = read_settings
        self.read_time = read_time

    def list_inventory(self, location: str) -> Survey:
        settings = self.read_settings()
        root = resolve_location(Path(location))
        if not settings.database.exists():
            list_entries(root, settings.database)
        with write_atlas(open_atlas(settings, self.read_time)) as atlas:
            return atlas.surveyor.survey(root, settings.database, self.read_time())

    def tag_inventory(self, location: str, tags: list[Tag]) -> Checked:
        settings = self.read_settings()
        root = resolve_location(Path(location))
        with write_atlas(open_atlas(settings, self.read_time)) as atlas:
            return atlas.tagger.tag(root, tags, self.read_time())

    def lease_range(self) -> Leased:
        settings = self.read_settings()
        with write_atlas(open_existing_atlas(settings, self.read_time)) as atlas:
            return atlas.leaser.lease_range(settings, self.read_time())

    def mark_range(self, range: RangeId, directives: list[str]) -> list[Item]:
        settings = self.read_settings()
        with write_atlas(open_existing_atlas(settings, self.read_time)) as atlas:
            return atlas.marker.mark(settings, range, directives, self.read_time())

    def commit_range(self, range: RangeId) -> Committed:
        settings = self.read_settings()
        with write_atlas(open_existing_atlas(settings, self.read_time)) as atlas:
            return atlas.committer.commit(settings, range, self.read_time())

    def resolve_range(self, range: RangeId, decisions: list[Decision]) -> Resolved:
        settings = self.read_settings()
        with write_atlas(open_existing_atlas(settings, self.read_time)) as atlas:
            return atlas.decider.resolve(settings, range, decisions, self.read_time())

    def revise_decisions(self, decisions: list[Decision]) -> list[Decided]:
        with write_atlas(open_existing_atlas(self.read_settings(), self.read_time)) as atlas:
            return atlas.decider.revise(decisions, self.read_time())

    def count_ranges(self) -> Counts:
        settings = self.read_settings()
        with read_atlas(open_existing_atlas(settings, self.read_time)) as atlas:
            return atlas.counter.count_ranges(settings, self.read_time())

    def get_entities(self, entities: list[EntityId]) -> list[Found]:
        with read_atlas(open_existing_atlas(self.read_settings(), self.read_time)) as atlas:
            return [atlas.lookup.read_entity(entity) for entity in entities]

    def search_entities(self, search: Text) -> list[Hit]:
        settings = self.read_settings()
        with read_atlas(open_existing_atlas(settings, self.read_time)) as atlas:
            return atlas.search.search(search, settings)

    def get_mentions(self, entities: list[EntityId]) -> list[Mentioned]:
        with write_atlas(open_existing_atlas(self.read_settings(), self.read_time)) as atlas:
            fill_lines(atlas, entities)
            found = [each for entity in dict.fromkeys(entities) for each in atlas.lookup.find_mentions(entity)]
        return require_lines(found)

    def merge_entities(self, entities: Annotated[list[ItemId], Field(min_length=2)]) -> Found:
        with write_atlas(open_existing_atlas(self.read_settings(), self.read_time)) as atlas:
            return atlas.lookup.read_entity(atlas.merger.merge_all(entities, self.read_time()))

    def edit_entity(
        self,
        entity: ItemId,
        label: Text | None = None,
        description: Text | None = None,
        aliases: list[Text] | None = None,
    ) -> Found:
        settings = self.read_settings()
        check_revision(label, description, aliases)
        with write_atlas(open_existing_atlas(settings, self.read_time)) as atlas:
            atlas.corrector.edit(entity, label, description, aliases, self.read_time())
            return atlas.lookup.read_entity(entity)


def build_tool(name: str, function: Callable[..., object], text: ToolText) -> FunctionTool:
    made = AtlasTool.from_function(function, name=name, description=text.description, output_schema=None)
    schema = compact_schema(TypeAdapter(JsonValue).validate_python(made.parameters))
    return made.model_copy(update={"parameters": describe_parameters(schema, text.parameters)})


def build_atlas_server(read_settings: Callable[[], RangeSearchSettings], read_time: Callable[[], datetime]) -> FastMCP:
    mcp = FastMCP("data-atlas", middleware=[Lean()])
    texts = read_tool_texts()
    tools = AtlasTools(read_settings, read_time)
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
