from collections.abc import Callable

from fastmcp.exceptions import ToolError
from fastmcp.exceptions import ValidationError as BadCall
from fastmcp.tools import FunctionTool, ToolResult
from pydantic import JsonValue, TypeAdapter, ValidationError

from agent_skills_mcp.atlas.errors import ItemsRefused, Refusal
from agent_skills_mcp.atlas.tools.problems import explain_validation_error, format_problem, format_refusal
from agent_skills_mcp.atlas.tools.schema import compact_schema, format_value


class AtlasTool(FunctionTool):
    async def run(self, arguments: dict[str, object]) -> ToolResult:
        try:
            return await super().run(arguments)
        except BadCall as error:
            match error.__cause__:
                case ValidationError() as cause:
                    problems = [explain_validation_error(each, self.parameters) for each in cause.errors()]
                    raise ToolError(format_refusal(problems)) from error
                case _:
                    raise
        except Refusal as why:
            problem = format_problem(why.argument, format_value(arguments.get(why.argument)), why.wrong, why.accepted)
            raise ToolError(format_refusal([problem])) from why
        except ItemsRefused as refused:
            problems = [
                format_problem(
                    f"{why.argument}[{index}]",
                    format_value(TypeAdapter(list[JsonValue]).validate_python(arguments[why.argument])[index]),
                    why.wrong,
                    why.accepted,
                )
                for index, why in sorted(refused.refusals.items())
            ]
            raise ToolError(format_refusal(problems)) from refused


def build_tool(function: Callable[..., object]) -> FunctionTool:
    made = AtlasTool.from_function(function, output_schema=None)
    schema = compact_schema(TypeAdapter(JsonValue).validate_python(made.parameters))
    return made.model_copy(update={"parameters": schema})
