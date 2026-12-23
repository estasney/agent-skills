from collections.abc import Sequence
from dataclasses import dataclass
from importlib.resources import files

from fastmcp.server.providers import Provider
from fastmcp.tools import Tool, ToolResult
from pydantic import TypeAdapter


@dataclass(frozen=True)
class Obstacle:
    reason: str
    output: str = ""

    def format_reply(self) -> str:
        return f"{self.reason}\n\n{self.output}" if self.output else self.reason


class StandInTool(Tool):
    reply: str

    async def run(self, arguments: dict[str, object]) -> ToolResult:
        return ToolResult(content=self.reply, is_error=True)


class StandInProvider(Provider):
    def __init__(self, obstacle: Obstacle) -> None:
        super().__init__()
        self.obstacle = obstacle

    async def _list_tools(self) -> Sequence[Tool]:
        return build_stand_in_tools(self.obstacle)


def list_atlas_tool_names() -> list[str]:
    text = files(__package__).joinpath("tool_names.json").read_text(encoding="utf-8")
    return TypeAdapter(list[str]).validate_json(text)


def build_stand_in_tools(obstacle: Obstacle) -> list[Tool]:
    return [
        StandInTool(
            name=name,
            description=f"Not available. {obstacle.reason}",
            parameters={"type": "object", "additionalProperties": True},
            reply=obstacle.format_reply(),
        )
        for name in list_atlas_tool_names()
    ]
