import json
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import mcp.types as mt
from fastmcp import FastMCP
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import Tool, ToolResult
from pydantic import Field, JsonValue, TypeAdapter

from data_atlas import classing, linking, marking, questions
from data_atlas.classing import Assign, ClassInfo, Unclassified
from data_atlas.inventory import Checked, Listed, Tag, survey, tag
from data_atlas.leases import Lease
from data_atlas.linking import Decision, NameItem, Result
from data_atlas.marking import MarkResult, Range
from data_atlas.questions import QuestionView
from data_atlas.store import Store, database, opened
from data_atlas.supervisor import Remaining
from data_atlas.supervisor import remaining as counted
from data_atlas.work import Page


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


def inventory_list(location: str) -> Listed:
    return survey(database(), Path(location))


def inventory_tag(location: str, tags: list[Tag]) -> Checked:
    return tag(database(), Path(location), tags)


def using[T](work: Callable[[Store], T]) -> T:
    store = opened()
    try:
        return work(store)
    finally:
        store.close()


def remaining(scope: str | None = None) -> Remaining:
    return using(lambda store: counted(store, scope))


def lease_range(scope: str | None = None) -> Lease[Range]:
    return using(lambda store: marking.lease_range(store, scope))


def mark_range(lease: str, fragments: list[str]) -> MarkResult:
    return using(lambda store: marking.mark_range(store, lease, fragments))


def lease_names(scope: str | None = None) -> Lease[list[NameItem]]:
    return using(lambda store: linking.lease_names(store, scope))


def link(lease: str, decisions: list[Decision]) -> list[Result]:
    return using(lambda store: linking.link(store, lease, decisions))


def ask_user(name_item: str) -> str:
    return using(lambda store: linking.ask_user(store, name_item))


def list_classes(cursor: str | None = None) -> Page[ClassInfo]:
    return using(lambda store: classing.list_classes(store, cursor))


def lease_entities(scope: str | None = None) -> Lease[list[Unclassified]]:
    return using(lambda store: classing.lease_entities(store, scope))


def classify(lease: str, decisions: list[Assign]) -> list[Result]:
    return using(lambda store: classing.classify(store, lease, decisions))


def propose_class(label: Annotated[str, Field(min_length=1)]) -> str:
    return using(lambda store: classing.propose_class(store, label))


def list_questions(cursor: str | None = None) -> Page[QuestionView]:
    return using(lambda store: questions.list_questions(store, cursor))


def answer(question: str, option: str) -> None:
    using(lambda store: questions.answer(store, question, option))


def tools() -> list[Callable[..., object]]:
    return [
        inventory_list,
        inventory_tag,
        remaining,
        lease_range,
        mark_range,
        lease_names,
        link,
        ask_user,
        list_classes,
        lease_entities,
        classify,
        propose_class,
        list_questions,
        answer,
    ]


def server() -> FastMCP:
    mcp = FastMCP("data-atlas", middleware=[Lean()])
    for tool in tools():
        made = Tool.from_function(tool, output_schema=None)
        made.parameters = TypeAdapter(dict[str, JsonValue]).validate_python(
            compact(TypeAdapter(JsonValue).validate_python(made.parameters))
        )
        mcp.add_tool(made)
    return mcp


def main() -> None:
    server().run(transport="stdio", show_banner=False)
