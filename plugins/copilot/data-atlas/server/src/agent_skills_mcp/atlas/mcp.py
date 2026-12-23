from collections.abc import Callable
from datetime import UTC, datetime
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
from agent_skills_mcp.atlas.deps import CallSettings, ReadingEngine, WritingEngine, build_atlas_lifespan
from agent_skills_mcp.atlas.leasing import Leased, lease_next_range
from agent_skills_mcp.atlas.listing import resolve_location
from agent_skills_mcp.atlas.lookup import Found, Mentioned, find_mentions, read_entities, require_lines
from agent_skills_mcp.atlas.marking import Item, mark_directives
from agent_skills_mcp.atlas.marks import read_finished_item
from agent_skills_mcp.atlas.merging import merge_targets, require_targets
from agent_skills_mcp.atlas.names import Text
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


def explain_failure(error: Exception, arguments: dict[str, object], schema: JsonValue) -> Exception:
    if found := list_problems(error, arguments, schema):
        return ToolError(str(Problems(found)))
    match error:
        case RuntimeError(__cause__=Exception() as cause):
            return explain_failure(cause, arguments, schema)
        case StatementError(orig=Exception() as original):
            return original
        case _:
            return error


class AtlasTool(FunctionTool):
    async def run(self, arguments: dict[str, object]) -> ToolResult:
        try:
            return await super().run(arguments)
        except Exception as error:
            match explain_failure(error, arguments, self.parameters):
                case failure if failure is error:
                    raise
                case failure:
                    raise failure from failure.__cause__


def list_inventory(
    location: str,
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
) -> Survey:
    root = resolve_location(Path(location))
    with engine.begin() as connection:
        return survey_location(connection, root, settings.database, datetime.now(UTC))


def tag_inventory(
    location: str,
    tags: list[Tag],
    engine: Engine = WritingEngine,
) -> Checked:
    root = resolve_location(Path(location))
    with engine.begin() as connection:
        return tag_entries(connection, root, tags, datetime.now(UTC))


def lease_range(
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
) -> Leased:
    with engine.begin() as connection:
        return lease_next_range(connection, settings, datetime.now(UTC))


def mark_range(
    range: RangeId,
    directives: list[str],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
) -> list[Item]:
    with engine.begin() as connection:
        return mark_directives(connection, settings, range, directives, datetime.now(UTC))


def commit_range(
    range: RangeId,
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
) -> Committed:
    with engine.begin() as connection:
        return commit_held_range(connection, settings, range, datetime.now(UTC))


def resolve_range(
    range: RangeId,
    decisions: list[Decision],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
) -> Resolved:
    with engine.begin() as connection:
        return resolve_items(connection, settings, range, decisions, datetime.now(UTC))


def revise_decisions(
    decisions: list[Decision],
    engine: Engine = WritingEngine,
) -> list[Decided]:
    with engine.begin() as connection:
        return apply_decisions(connection, decisions, partial(read_finished_item, connection), datetime.now(UTC))


def count_ranges(
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = ReadingEngine,
) -> Counts:
    with engine.begin() as connection:
        return count_all_ranges(connection, settings, datetime.now(UTC))


def get_entities(
    entities: list[EntityId],
    engine: Engine = ReadingEngine,
) -> list[Found]:
    with engine.begin() as connection:
        return read_entities(connection, entities)


def search_entities(
    search: Text,
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = ReadingEngine,
) -> list[Hit]:
    with engine.begin() as connection:
        return search_names(connection, search, settings)


def get_mentions(
    entities: list[EntityId],
    engine: Engine = WritingEngine,
) -> list[Mentioned]:
    with engine.begin() as connection:
        fill_lines(connection, entities)
        found = [each for entity in dict.fromkeys(entities) for each in find_mentions(connection, entity)]
    return require_lines(found)


def merge_entities(
    entities: Annotated[list[ItemId], Field(min_length=2)],
    engine: Engine = WritingEngine,
) -> Found:
    with engine.begin() as connection:
        targets = require_targets(connection, entities)
        kept = merge_targets(connection, build_worker_agent(), targets, datetime.now(UTC))
        [found] = read_entities(connection, [kept])
    return found


def edit_entity(
    entity: ItemId,
    label: Text | None = None,
    description: Text | None = None,
    aliases: list[Text] | None = None,
    engine: Engine = WritingEngine,
) -> Found:
    check_revision(label, description, aliases)
    with engine.begin() as connection:
        revise_entity(connection, entity, label, description, aliases, datetime.now(UTC))
        [found] = read_entities(connection, [entity])
    return found


def build_tool(name: str, function: Callable[..., object], text: ToolText) -> FunctionTool:
    made = AtlasTool.from_function(function, name=name, description=text.description, output_schema=None)
    schema = compact_schema(TypeAdapter(JsonValue).validate_python(made.parameters))
    return made.model_copy(update={"parameters": describe_parameters(schema, text.parameters)})


def build_atlas_server(read_settings: Callable[[], RangeSearchSettings], data_folder: Path) -> FastMCP:
    mcp = FastMCP("data-atlas", lifespan=build_atlas_lifespan(read_settings, data_folder), middleware=[Lean()])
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
