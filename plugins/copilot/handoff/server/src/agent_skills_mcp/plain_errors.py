import mcp.types as mt
from fastmcp.exceptions import ToolError
from fastmcp.exceptions import ValidationError as BadCall
from fastmcp.server.dependencies import get_context
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import ToolResult
from pydantic import JsonValue, TypeAdapter, ValidationError

from agent_skills_mcp.accepted import field_names
from agent_skills_mcp.problems import Problem, Problems, shown
from agent_skills_mcp.schema import compact
from agent_skills_mcp.validation import invalid


def unknown(arguments: dict[str, object], schema: JsonValue) -> list[Problem]:
    match schema:
        case {"properties": dict(properties)}:
            return [
                Problem(name=name, sent=shown(value), wrong="Unexpected argument", accepted=field_names(schema))
                for name, value in arguments.items()
                if name not in properties
            ]
        case _:
            return []


def problems(error: Exception, arguments: dict[str, object], schema: JsonValue) -> list[Problem]:
    match error:
        case BadCall(__cause__=ValidationError() as cause):
            return [invalid(each, schema) for each in cause.errors()]
        case ToolError(__cause__=TypeError()):
            return unknown(arguments, schema)
        case _:
            return []


class PlainErrors(Middleware):
    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        try:
            return await call_next(context)
        except (BadCall, ToolError) as error:
            tool = await get_context().fastmcp.get_tool(context.message.name)
            schema = compact(TypeAdapter(JsonValue).validate_python(tool.parameters if tool else {}))
            match problems(error, context.message.arguments or {}, schema):
                case []:
                    raise
                case found:
                    raise ToolError(str(Problems(found))) from error
