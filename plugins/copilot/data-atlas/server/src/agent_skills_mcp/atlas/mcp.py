from collections.abc import Callable
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools import FunctionTool, ToolResult
from pydantic import Field, JsonValue, TypeAdapter
from sqlalchemy import Engine
from sqlalchemy.exc import StatementError

from agent_skills_mcp.atlas.chunks import RangeId
from agent_skills_mcp.atlas.committing import Committed, commit_held_range
from agent_skills_mcp.atlas.correcting import check_revision, revise_entity
from agent_skills_mcp.atlas.counting import Counts, count_all_ranges
from agent_skills_mcp.atlas.deciding import apply_decisions, resolve_items
from agent_skills_mcp.atlas.decisions import Decided, Decision, Resolved
from agent_skills_mcp.atlas.deps import CallSettings, ReadingEngine, ReadTime, WritingEngine, build_atlas_lifespan
from agent_skills_mcp.atlas.leasing import Leased, lease_next_range
from agent_skills_mcp.atlas.listing import list_entries, resolve_location
from agent_skills_mcp.atlas.lookup import Found, Mentioned, find_mentions, read_entity, require_lines
from agent_skills_mcp.atlas.marking import Item, mark_directives
from agent_skills_mcp.atlas.marks import read_finished_item
from agent_skills_mcp.atlas.merging import merge_targets, require_targets
from agent_skills_mcp.atlas.names import Text
from agent_skills_mcp.atlas.preparing import open_existing, open_prepared
from agent_skills_mcp.atlas.records import EntityId, ItemId, build_worker_agent
from agent_skills_mcp.atlas.refusals import list_problems
from agent_skills_mcp.atlas.search import Hit, search_names
from agent_skills_mcp.atlas.settings import RangeSearchSettings
from agent_skills_mcp.atlas.surveying import Survey, survey_location
from agent_skills_mcp.atlas.tagging import Checked, Tag, tag_entries
from agent_skills_mcp.atlas.tools import ToolText, describe_parameters, read_tool_texts
from agent_skills_mcp.atlas.trimming import Lean
from agent_skills_mcp.atlas.upgrading import fill_lines
from agent_skills_mcp.problems import Problems
from agent_skills_mcp.schema import compact_schema


class AtlasTool(FunctionTool):
    async def run(self, arguments: dict[str, object]) -> ToolResult:
        try:
            return await super().run(arguments)
        except StatementError as error:
            raise (error.orig or error) from None
        except Exception as error:
            match list_problems(error, arguments, self.parameters):
                case []:
                    raise
                case found:
                    raise ToolError(str(Problems(found))) from error


def list_inventory(
    location: str,
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
    read_time: Callable[[], datetime] = ReadTime,
) -> Survey:
    root = resolve_location(Path(location))
    if not settings.database.exists():
        list_entries(root, settings.database)
    with open_prepared(engine, settings, read_time) as connection:
        return survey_location(connection, root, settings.database, read_time())


def tag_inventory(
    location: str,
    tags: list[Tag],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
    read_time: Callable[[], datetime] = ReadTime,
) -> Checked:
    root = resolve_location(Path(location))
    with open_prepared(engine, settings, read_time) as connection:
        return tag_entries(connection, root, tags, read_time())


def lease_range(
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
    read_time: Callable[[], datetime] = ReadTime,
) -> Leased:
    with open_existing(engine, settings, read_time) as connection:
        return lease_next_range(connection, settings, read_time())


def mark_range(
    range: RangeId,
    directives: list[str],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
    read_time: Callable[[], datetime] = ReadTime,
) -> list[Item]:
    with open_existing(engine, settings, read_time) as connection:
        return mark_directives(connection, settings, range, directives, read_time())


def commit_range(
    range: RangeId,
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
    read_time: Callable[[], datetime] = ReadTime,
) -> Committed:
    with open_existing(engine, settings, read_time) as connection:
        return commit_held_range(connection, settings, range, read_time())


def resolve_range(
    range: RangeId,
    decisions: list[Decision],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
    read_time: Callable[[], datetime] = ReadTime,
) -> Resolved:
    with open_existing(engine, settings, read_time) as connection:
        return resolve_items(connection, settings, range, decisions, read_time())


def revise_decisions(
    decisions: list[Decision],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
    read_time: Callable[[], datetime] = ReadTime,
) -> list[Decided]:
    with open_existing(engine, settings, read_time) as connection:
        return apply_decisions(connection, decisions, partial(read_finished_item, connection), read_time())


def count_ranges(
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = ReadingEngine,
    read_time: Callable[[], datetime] = ReadTime,
) -> Counts:
    with open_existing(engine, settings, read_time) as connection:
        return count_all_ranges(connection, settings, read_time())


def get_entities(
    entities: list[EntityId],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = ReadingEngine,
    read_time: Callable[[], datetime] = ReadTime,
) -> list[Found]:
    with open_existing(engine, settings, read_time) as connection:
        return [read_entity(connection, entity) for entity in entities]


def search_entities(
    search: Text,
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = ReadingEngine,
    read_time: Callable[[], datetime] = ReadTime,
) -> list[Hit]:
    with open_existing(engine, settings, read_time) as connection:
        return search_names(connection, search, settings)


def get_mentions(
    entities: list[EntityId],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
    read_time: Callable[[], datetime] = ReadTime,
) -> list[Mentioned]:
    with open_existing(engine, settings, read_time) as connection:
        fill_lines(connection, entities)
        found = [each for entity in dict.fromkeys(entities) for each in find_mentions(connection, entity)]
    return require_lines(found)


def merge_entities(
    entities: Annotated[list[ItemId], Field(min_length=2)],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
    read_time: Callable[[], datetime] = ReadTime,
) -> Found:
    with open_existing(engine, settings, read_time) as connection:
        targets = require_targets(connection, entities)
        return read_entity(connection, merge_targets(connection, build_worker_agent(), targets, read_time()))


def edit_entity(
    entity: ItemId,
    label: Text | None = None,
    description: Text | None = None,
    aliases: list[Text] | None = None,
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
    read_time: Callable[[], datetime] = ReadTime,
) -> Found:
    check_revision(label, description, aliases)
    with open_existing(engine, settings, read_time) as connection:
        revise_entity(connection, entity, label, description, aliases, read_time())
        return read_entity(connection, entity)


def build_tool(name: str, function: Callable[..., object], text: ToolText) -> FunctionTool:
    made = AtlasTool.from_function(function, name=name, description=text.description, output_schema=None)
    schema = compact_schema(TypeAdapter(JsonValue).validate_python(made.parameters))
    return made.model_copy(update={"parameters": describe_parameters(schema, text.parameters)})


def build_atlas_server(read_settings: Callable[[], RangeSearchSettings], read_time: Callable[[], datetime]) -> FastMCP:
    mcp = FastMCP("data-atlas", lifespan=build_atlas_lifespan(read_settings, read_time), middleware=[Lean()])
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
