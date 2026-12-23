import asyncio
from collections.abc import Callable, Sequence

import mcp.types as mt
from fastmcp.prompts import Prompt
from fastmcp.resources import Resource, ResourceTemplate
from fastmcp.server.dependencies import get_context
from fastmcp.server.providers.proxy import ProxyProvider
from fastmcp.tools import Tool

from agent_skills_mcp.atlas.install import AtlasInstaller
from agent_skills_mcp.atlas.obstacle import Obstacle
from agent_skills_mcp.atlas.preparing import explain_failed_start, prepare_start
from agent_skills_mcp.atlas.proxy import build_atlas_proxy
from agent_skills_mcp.atlas.standin import build_stand_in_tools


class AtlasProvider(ProxyProvider):
    def __init__(
        self,
        command: list[str],
        read_variables: Callable[[], dict[str, str]],
        installer: AtlasInstaller,
        start_seconds: float,
    ) -> None:
        super().__init__(build_atlas_proxy(command, {}).client_factory)
        self.command = command
        self.read_variables = read_variables
        self.installer = installer
        self.start_seconds = start_seconds
        self.variables: dict[str, str] = {}
        self.connected = False
        self.replaced = False
        self.preparing = asyncio.Lock()

    def try_connect(self) -> Obstacle | None:
        match prepare_start(self.read_variables, self.installer):
            case Obstacle() as obstacle:
                return obstacle
            case variables:
                self.connect(variables)
                return None

    def connect(self, variables: dict[str, str]) -> None:
        self.variables = variables
        self.client_factory = build_atlas_proxy(self.command, variables).client_factory
        self.connected = True

    async def find_obstacle(self) -> Obstacle | None:
        async with self.preparing:
            return None if self.connected else await asyncio.to_thread(self.try_connect)

    def replace_tools(self, obstacle: Obstacle) -> Sequence[Tool]:
        self.replaced = True
        return build_stand_in_tools(obstacle)

    async def _list_tools(self) -> Sequence[Tool]:
        if (obstacle := await self.find_obstacle()) is not None:
            return self.replace_tools(obstacle)
        try:
            tools = await super()._list_tools()
        except Exception as error:  # noqa: BLE001
            return self.replace_tools(
                await asyncio.to_thread(explain_failed_start, self.command, self.variables, self.start_seconds, error)
            )
        if self.replaced:
            self.replaced = False
            await get_context().send_notification(mt.ToolListChangedNotification())
        return tools

    async def _list_resources(self) -> Sequence[Resource]:
        return []

    async def _list_resource_templates(self) -> Sequence[ResourceTemplate]:
        return []

    async def _list_prompts(self) -> Sequence[Prompt]:
        return []
