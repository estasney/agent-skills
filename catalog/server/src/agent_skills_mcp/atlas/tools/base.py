from collections.abc import Callable

from fastmcp.exceptions import ToolError
from fastmcp.tools import FunctionTool, ToolResult
from pydantic import JsonValue, TypeAdapter

from agent_skills_mcp.atlas.errors.base import Refusal
from agent_skills_mcp.problems import Problems
from agent_skills_mcp.schema import compact_schema


class AtlasTool(FunctionTool):
    async def run(self, arguments: dict[str, object]) -> ToolResult:
        try:
            return await self.run_unwrapped(arguments)
        except Refusal as refusal:
            raise ToolError(str(Problems(refusal.list_problems(arguments)))) from refusal

    async def run_unwrapped(self, arguments: dict[str, object]) -> ToolResult:
        try:
            return await super().run(arguments)
        except RuntimeError as error:
            match error.__cause__:
                case Exception() as cause:
                    raise cause from cause.__cause__
                case _:
                    raise


def build_tool(function: Callable[..., object]) -> FunctionTool:
    made = AtlasTool.from_function(function, output_schema=None)
    schema = compact_schema(TypeAdapter(JsonValue).validate_python(made.parameters))
    return made.model_copy(update={"parameters": schema})
