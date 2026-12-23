import asyncio
import os
from collections.abc import Callable, Sequence

import mcp.types as mt
from fastmcp.prompts import Prompt
from fastmcp.resources import Resource, ResourceTemplate
from fastmcp.server.dependencies import get_context
from fastmcp.server.providers import Provider
from fastmcp.server.providers.proxy import ProxyProvider
from fastmcp.tools import Tool

from agent_skills_mcp.atlas.install import AtlasInstaller
from agent_skills_mcp.atlas.proxy import build_atlas_command, build_atlas_proxy
from agent_skills_mcp.atlas.standin import Obstacle, StandInProvider, build_stand_in_tools
from agent_skills_mcp.atlas.variables import build_atlas_variables
from agent_skills_mcp.processes import describe_failure, get_output, run_command
from agent_skills_mcp.settings import ServerSettings
from agent_skills_mcp.user_settings.errors import BadSettings
from agent_skills_mcp.user_settings.find import find_user_settings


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

    def prepare(self) -> Obstacle | None:
        if (missing := self.installer.find_missing_files()) is not None:
            return missing
        try:
            variables = self.read_variables()
        except (OSError, BadSettings) as error:
            return Obstacle(
                f"Data Atlas has no settings to run with. {error}\n"
                "Correct the file with update_settings, then call again."
            )
        if (problem := self.installer.find_install_problem()) is not None:
            return problem
        self.connect(variables)
        return None

    def connect(self, variables: dict[str, str]) -> None:
        self.variables = variables
        self.client_factory = build_atlas_proxy(self.command, variables).client_factory
        self.connected = True

    def explain_failed_start(self, error: Exception) -> Obstacle:
        outcome = run_command(self.command, self.start_seconds, {**os.environ, **self.variables})
        why = describe_failure(self.command[0], outcome) or error
        return Obstacle(f"Data Atlas did not start. {why}. The next call tries again.", get_output(outcome))

    async def find_obstacle(self) -> Obstacle | None:
        async with self.preparing:
            return None if self.connected else await asyncio.to_thread(self.prepare)

    def stand_in(self, obstacle: Obstacle) -> Sequence[Tool]:
        self.replaced = True
        return build_stand_in_tools(obstacle)

    async def _list_tools(self) -> Sequence[Tool]:
        if (obstacle := await self.find_obstacle()) is not None:
            return self.stand_in(obstacle)
        try:
            tools = await super()._list_tools()
        except Exception as error:  # noqa: BLE001
            return self.stand_in(await asyncio.to_thread(self.explain_failed_start, error))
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


def build_atlas_provider(settings: ServerSettings) -> Provider:
    if settings.atlas_dir is None:
        return StandInProvider(
            Obstacle("Data Atlas cannot start. This server was started without --atlas-dir. Install the plugin again.")
        )
    return AtlasProvider(
        build_atlas_command(settings.atlas_dir),
        lambda: build_atlas_variables(settings, find_user_settings(settings)),
        AtlasInstaller(
            settings.atlas_dir, settings.data_dir / settings.atlas_install_log, settings.atlas_check_seconds
        ),
        settings.atlas_start_seconds,
    )
