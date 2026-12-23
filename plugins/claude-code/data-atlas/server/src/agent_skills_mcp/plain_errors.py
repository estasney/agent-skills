import mcp.types as mt
from fastmcp.exceptions import ToolError
from fastmcp.exceptions import ValidationError as BadCall
from fastmcp.server.dependencies import get_context
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import ToolResult
from pydantic import JsonValue, TypeAdapter, ValidationError

from agent_skills_mcp.accepted import describe_fields
from agent_skills_mcp.problems import Problem, Problems, format_value
from agent_skills_mcp.schema import compact_schema
from agent_skills_mcp.validation import describe_unknown_field, explain_validation_error


def list_unknown_arguments(arguments: dict[str, object], schema: JsonValue) -> list[Problem]:
    match schema:
        case {"properties": dict(properties)}:
            return [
                Problem(
                    name=name,
                    sent=format_value(value),
                    wrong=describe_unknown_field(),
                    accepted=describe_fields(schema),
                )
                for name, value in arguments.items()
                if name not in properties
            ]
        case _:
            return []


def list_call_problems(error: Exception, arguments: dict[str, object], schema: JsonValue) -> list[Problem]:
    match error:
        case BadCall(__cause__=ValidationError() as cause):
            return [explain_validation_error(each, schema) for each in cause.errors()]
        case ToolError(__cause__=TypeError()):
            return list_unknown_arguments(arguments, schema)
        case ToolError(__cause__=Problems(problems=found)):
            return found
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
            schema = compact_schema(TypeAdapter(JsonValue).validate_python(tool.parameters if tool else {}))
            match list_call_problems(error, context.message.arguments or {}, schema):
                case []:
                    raise
                case found:
                    raise ToolError(str(Problems(found))) from error
