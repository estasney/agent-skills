import asyncio
import os
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

import mcp.types as mt
from fastmcp.prompts import Prompt
from fastmcp.resources import Resource, ResourceTemplate
from fastmcp.server.dependencies import get_context
from fastmcp.server.providers.proxy import ProxyProvider
from fastmcp.tools import Tool, ToolResult

from agent_skills_mcp.atlas.install import atlas_installed, failure, start_atlas_install, start_problem
from agent_skills_mcp.atlas.proxy import atlas_command, atlas_root, atlas_variables, build_atlas_proxy
from agent_skills_mcp.settings import BadSettings, ServerSettings


def atlas_tool_names() -> list[str]:
    return [
        "inventory_list",
        "inventory_tag",
        "lease_range",
        "mark",
        "resolve",
        "commit",
        "revise",
        "status",
        "get_entities",
        "search_entities",
        "get_mentions",
        "merge_entities",
        "edit_entity",
    ]


class Unavailable(Tool):
    reason: str

    async def run(self, arguments: dict[str, object]) -> ToolResult:
        return ToolResult(content=self.reason, is_error=True)


def unavailable(reason: str) -> list[Tool]:
    return [
        Unavailable(
            name=name,
            description=f"Not available. {reason}",
            parameters={"type": "object", "additionalProperties": True},
            reason=reason,
        )
        for name in atlas_tool_names()
    ]


class AtlasProvider(ProxyProvider):
    def __init__(self, root: Path, command: list[str], variables: Callable[[], dict[str, str]], log: Path) -> None:
        super().__init__(build_atlas_proxy(command, {}).client_factory)
        self.root = root
        self.command = command
        self.read_variables = variables
        self.variables: dict[str, str] = {}
        self.log = log
        self.installed = False
        self.replaced = False
        self.install: subprocess.Popen[bytes] | None = None
        self.checking = asyncio.Lock()

    def missing(self) -> str | None:
        if not (self.root / "pyproject.toml").is_file():
            return f"Data Atlas cannot start: its files are missing from {self.root}. Install the plugin again."
        try:
            variables = self.read_variables()
        except (OSError, BadSettings) as error:
            return f"Data Atlas has no settings to run with. {error}\nCorrect the file with update_settings, then call again."
        match self.install, self.install and self.install.poll():
            case subprocess.Popen(), None:
                return "Data Atlas is being installed. Call the tool again in a minute."
            case _, int(code) if code != 0:
                self.install = None
                why = failure(self.log.read_text(encoding="utf-8", errors="replace")) or f"uv ended with code {code}"
                return (
                    f"Data Atlas could not be installed: {why}. The full output is in {self.log}. "
                    "The next call tries the install again."
                )
            case _:
                pass
        if atlas_installed(self.root):
            self.variables = variables
            self.client_factory = build_atlas_proxy(self.command, variables).client_factory
            self.installed = True
            return None
        try:
            self.install = start_atlas_install(self.root, self.log)
        except OSError as error:
            return f"Data Atlas could not be installed: {error}."
        return "Data Atlas is not installed yet. The install has started. Call the tool again in a minute."

    async def reason(self) -> str | None:
        async with self.checking:
            return None if self.installed else await asyncio.to_thread(self.missing)

    async def _list_tools(self) -> Sequence[Tool]:
        if (reason := await self.reason()) is not None:
            self.replaced = True
            return unavailable(reason)
        try:
            tools = await super()._list_tools()
        except Exception as error:  # noqa: BLE001
            why = await asyncio.to_thread(start_problem, self.command, {**os.environ, **self.variables}) or error
            self.replaced = True
            return unavailable(f"Data Atlas did not start: {why}. The next call tries again.")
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


def build_atlas_provider(settings: ServerSettings) -> AtlasProvider:
    root = atlas_root(settings)
    return AtlasProvider(
        root,
        atlas_command(root),
        lambda: atlas_variables(settings, settings.current_user_settings()),
        settings.data_dir / "data-atlas-install.log",
    )
