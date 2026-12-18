import json
from pathlib import Path

import mcp.types as mt
from fastmcp import FastMCP
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import Tool, ToolResult
from pydantic import JsonValue, TypeAdapter

from data_atlas.annotate import Marked, Pending, Text, Version, files, mark, read
from data_atlas.entities import Found, lookup
from data_atlas.inventory import Checked, Row, Tag, survey, tag
from data_atlas.store import EntityId, database_path


def lean(value: JsonValue) -> JsonValue:
    match value:
        case dict():
            return {key: kept for key, item in value.items() if (kept := lean(item)) not in (None, [], {}, False)}
        case list():
            return [lean(item) for item in value]
        case _:
            return value


def leaned(result: ToolResult) -> ToolResult:
    match result.content:
        case [mt.TextContent(text=text)] if not result.is_error:
            match lean(TypeAdapter(JsonValue).validate_json(text)):
                case dict() as found:
                    data = found
                case other:
                    data = {"result": other}
            return ToolResult(
                content=json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                structured_content=data,
                meta=result.meta,
                is_error=result.is_error,
            )
        case _:
            return result


class Lean(Middleware):
    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        return leaned(await call_next(context))


def compact(schema: JsonValue) -> JsonValue:
    match schema:
        case {"anyOf": [dict() as one, {"type": "null"}]}:
            rest = {key: value for key, value in schema.items() if key not in ("anyOf", "default", "title")}
            return compact({**one, **rest})
        case dict():
            return {
                key: compact(value)
                for key, value in schema.items()
                if key != "title" and not (key == "default" and value in (None, [], False))
            }
        case list():
            return [compact(value) for value in schema]
        case _:
            return schema


def inventory_list(location: str) -> list[Row]:
    return survey(database_path(), Path(location))


def inventory_tag(location: str, tags: list[Tag]) -> Checked:
    return tag(database_path(), Path(location), tags)


def annotate_files(location: str) -> list[Pending]:
    return files(database_path(), Path(location))


def annotate_read(location: str, path: str) -> Text:
    return read(database_path(), Path(location), path)


def annotate_mark(location: str, path: str, version: Version, start: int, end: int, fragments: list[str]) -> Marked:
    return mark(database_path(), Path(location), path, version, start, end, fragments)


def get_entities(entities: list[EntityId]) -> list[Found]:
    return lookup(database_path(), entities)


def server() -> FastMCP:
    mcp = FastMCP("data-atlas", middleware=[Lean()])
    for tool in (inventory_list, inventory_tag, annotate_files, annotate_read, annotate_mark, get_entities):
        made = Tool.from_function(tool, output_schema=None)
        made.parameters = TypeAdapter(dict[str, JsonValue]).validate_python(
            compact(TypeAdapter(JsonValue).validate_python(made.parameters))
        )
        mcp.add_tool(made)
    return mcp


def main() -> None:
    server().run(transport="stdio", show_banner=False)
