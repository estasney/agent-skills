import json

import mcp.types as mt
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import ToolResult
from pydantic import JsonValue, TypeAdapter


def dropped(value: JsonValue) -> bool:
    match value:
        case None | False:
            return True
        case dict() | list():
            return not value
        case _:
            return False


def lean(value: JsonValue) -> JsonValue:
    match value:
        case dict():
            return {key: kept for key, item in value.items() if not dropped(kept := lean(item))}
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
