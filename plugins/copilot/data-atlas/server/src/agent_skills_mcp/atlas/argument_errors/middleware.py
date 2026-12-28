import pydantic
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError, ValidationError
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import Tool, ToolResult
from mcp_types import CallToolRequestParams

from agent_skills_mcp.atlas.argument_errors.plain_errors import describe_argument_errors


class RewritePydanticErrors(Middleware):
    """
    Replaces the Pydantic text for the arguments that a tool refuses with one plain line for each error.
    Every other error of a tool call passes as it is.
    """

    def __init__(self, server: FastMCP) -> None:
        self.server = server

    async def on_call_tool(
        self, context: MiddlewareContext[CallToolRequestParams], call_next: CallNext[CallToolRequestParams, ToolResult]
    ) -> ToolResult:
        try:
            return await call_next(context)
        except ValidationError as refused:
            match refused.__cause__, await self.server.get_tool(context.message.name):
                case pydantic.ValidationError() as cause, Tool(parameters=parameters):
                    raise ToolError("\n".join(describe_argument_errors(cause, parameters))) from refused
                case _:
                    raise
