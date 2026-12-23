import json

import mcp.types as mt
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import ToolResult
from pydantic import JsonValue, TypeAdapter


def is_droppable(value: JsonValue) -> bool:
    match value:
        case None | False:
            return True
        case dict() | list():
            return not value
        case _:
            return False


def trim_value(value: JsonValue) -> JsonValue:
    match value:
        case dict():
            return {key: kept for key, item in value.items() if not is_droppable(kept := trim_value(item))}
        case list():
            return [trim_value(item) for item in value]
        case _:
            return value


def trim_result(result: ToolResult) -> ToolResult:
    found: JsonValue
    match result.content:
        case [] if not result.is_error:
            found = []
        case [mt.TextContent(text=text)] if not result.is_error:
            found = TypeAdapter(JsonValue).validate_json(text)
        case _:
            return result
    match found:
        case dict():
            data = {
                key: kept
                for key, item in found.items()
                if not is_droppable(kept := trim_value(item)) or key == "result"
            }
        case _:
            data = {"result": trim_value(found)}
    return ToolResult(
        content=json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        structured_content=data,
        meta=result.meta,
        is_error=result.is_error,
    )


class Lean(Middleware):
    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        return trim_result(await call_next(context))
