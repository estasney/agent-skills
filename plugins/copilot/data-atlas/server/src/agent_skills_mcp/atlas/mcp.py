from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools import FunctionTool, ToolResult
from pydantic import Field, JsonValue, TypeAdapter
from sqlalchemy import Engine
from sqlalchemy.exc import StatementError

from agent_skills_mcp.atlas.deps import CallSettings, ReadingEngine, WritingEngine, build_atlas_lifespan
from agent_skills_mcp.atlas.entities import merges
from agent_skills_mcp.atlas.entities.edits import edit_terms
from agent_skills_mcp.atlas.entities.search import read_entities, read_mentions, search_names
from agent_skills_mcp.atlas.extraction.decisions import resolve_items, revise_items
from agent_skills_mcp.atlas.extraction.leases import count_chunks, lease_chunk
from agent_skills_mcp.atlas.extraction.marks import mark_directives
from agent_skills_mcp.atlas.extraction.ranges import commit_stage
from agent_skills_mcp.atlas.inventory.listing import resolve_location
from agent_skills_mcp.atlas.inventory.survey import survey_location
from agent_skills_mcp.atlas.inventory.tags import tag_files
from agent_skills_mcp.atlas.models.base import Text
from agent_skills_mcp.atlas.models.changes import build_server_agent, build_worker_agent
from agent_skills_mcp.atlas.models.entities import Found, Hit, Mentioned
from agent_skills_mcp.atlas.models.extraction import (
    Committed,
    Counts,
    Decided,
    Decision,
    Item,
    Leased,
    NothingLeft,
    Resolved,
)
from agent_skills_mcp.atlas.models.ids import SentEntity, SentRange
from agent_skills_mcp.atlas.models.inventory import Checked, Survey, Tag
from agent_skills_mcp.atlas.refusals import list_problems
from agent_skills_mcp.atlas.settings import RangeSearchSettings
from agent_skills_mcp.atlas.tools import ToolText, describe_parameters, read_tool_texts
from agent_skills_mcp.atlas.trimming import Lean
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
        return survey_location(connection, build_server_agent(), settings, root, datetime.now(UTC))


def tag_inventory(
    location: str,
    tags: list[Tag],
    engine: Engine = WritingEngine,
) -> Checked:
    root = resolve_location(Path(location))
    with engine.begin() as connection:
        return tag_files(connection, build_worker_agent(), root, tags, datetime.now(UTC))


def lease_range(
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
) -> Leased | NothingLeft:
    with engine.begin() as connection:
        return lease_chunk(connection, settings, datetime.now(UTC))


def mark_range(
    range: SentRange,
    directives: list[str],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
) -> list[Item]:
    with engine.begin() as connection:
        return mark_directives(connection, settings, range, directives, datetime.now(UTC))


def commit_range(
    range: SentRange,
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
) -> Committed:
    with engine.begin() as connection:
        return commit_stage(connection, settings, range, datetime.now(UTC))


def resolve_range(
    range: SentRange,
    decisions: list[Decision],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
) -> Resolved:
    with engine.begin() as connection:
        return resolve_items(connection, build_worker_agent(), settings, range, decisions, datetime.now(UTC))


def revise_decisions(
    decisions: list[Decision],
    engine: Engine = WritingEngine,
) -> list[Decided]:
    with engine.begin() as connection:
        return revise_items(connection, build_worker_agent(), decisions, datetime.now(UTC))


def count_ranges(
    engine: Engine = ReadingEngine,
) -> Counts:
    with engine.begin() as connection:
        return count_chunks(connection, datetime.now(UTC))


def get_entities(
    entities: list[SentEntity],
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
        return search_names(connection, settings, search)


def get_mentions(
    entities: list[SentEntity],
    engine: Engine = ReadingEngine,
) -> list[Mentioned]:
    with engine.begin() as connection:
        return read_mentions(connection, entities)


def merge_entities(
    entities: Annotated[list[SentEntity], Field(min_length=2)],
    engine: Engine = WritingEngine,
) -> Found:
    with engine.begin() as connection:
        kept = merges.merge_entities(connection, build_worker_agent(), entities, datetime.now(UTC))
        [found] = read_entities(connection, [kept])
    return found


def edit_entity(
    entity: SentEntity,
    label: Text | None = None,
    description: Text | None = None,
    aliases: list[Text] | None = None,
    engine: Engine = WritingEngine,
) -> Found:
    with engine.begin() as connection:
        edit_terms(connection, build_worker_agent(), entity, label, description, aliases, datetime.now(UTC))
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
