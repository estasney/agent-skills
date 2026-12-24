from collections.abc import Callable

from fastmcp.exceptions import ToolError
from fastmcp.tools import FunctionTool, ToolResult
from pydantic import JsonValue, TypeAdapter

from agent_skills_mcp.atlas.errors import ItemsRefused, Refusal
from agent_skills_mcp.problems import Problem, Problems, format_value
from agent_skills_mcp.schema import compact_schema


class AtlasTool(FunctionTool):
    async def run(self, arguments: dict[str, object]) -> ToolResult:
        try:
            return await super().run(arguments)
        except Refusal as why:
            problem = Problem(
                name=why.argument,
                sent=format_value(arguments.get(why.argument)),
                wrong=why.wrong,
                accepted=why.accepted,
            )
            raise ToolError(str(Problems([problem]))) from why
        except ItemsRefused as refused:
            problems = [
                Problem(
                    name=f"{why.argument}[{index}]",
                    sent=format_value(TypeAdapter(list[JsonValue]).validate_python(arguments[why.argument])[index]),
                    wrong=why.wrong,
                    accepted=why.accepted,
                )
                for index, why in sorted(refused.refusals.items())
            ]
            raise ToolError(str(Problems(problems))) from refused


def build_tool(function: Callable[..., object]) -> FunctionTool:
    made = AtlasTool.from_function(function, output_schema=None)
    schema = compact_schema(TypeAdapter(JsonValue).validate_python(made.parameters))
    return made.model_copy(update={"parameters": schema})
