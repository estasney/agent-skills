import shutil
from collections.abc import Mapping
from pathlib import Path

from jinja2 import Environment

from agent_skills_mcp.settings import ToolGroup
from skillbuild.group_files import list_unused_folders
from skillbuild.models import Harness, McpConfig, McpServer, Plugin, ServerHooks, ServerUse, load_yaml
from skillbuild.output import write_json
from skillbuild.render import render_hooks
from skillbuild.user_config import build_user_config_option, build_user_settings_env


def build_manifest_entry(
    server: McpServer, plugin_root: str, tool_groups: list[ToolGroup], extra_env: Mapping[str, str]
) -> dict[str, object]:
    return {
        "type": server.type,
        "command": server.command,
        "args": [
            arg.replace("{plugin_root}", plugin_root).replace("{tool_groups}", ",".join(tool_groups))
            for arg in server.args
        ],
        **({"env": extra_env} if extra_env else {}),
    }


def build_mcp_servers(catalog: Path, harness: Harness, plugin: Plugin, server: ServerUse) -> dict[str, object]:
    config = load_yaml(McpConfig, catalog / "mcp.yaml")
    extra_env = (
        {} if harness.user_config is None else build_user_settings_env(harness.user_config, plugin.user_settings)
    )
    return {
        name.replace("{plugin}", plugin.name): build_manifest_entry(
            entry,
            harness.variables.plugin_root,
            server.tool_groups,
            extra_env,
        )
        for name, entry in config.servers.items()
    }


def copy_server(catalog: Path, plugin_root: Path, server: ServerUse) -> None:
    shutil.copytree(
        catalog / "server",
        plugin_root / "server",
        ignore=shutil.ignore_patterns(".venv", "__pycache__", "*.egg-info", ".pytest_cache"),
    )
    for folder in list_unused_folders(catalog, server):
        shutil.rmtree(plugin_root / "server" / folder)


def write_hooks(env: Environment, plugin_root: Path, hooks: ServerHooks) -> None:
    write_json(plugin_root / "hooks" / "hooks.json", render_hooks(env, hooks))


def build_server_fields(catalog: Path, harness: Harness, plugin: Plugin, server: ServerUse) -> dict[str, object]:
    hook_fields: dict[str, object] = (
        {harness.server_hooks.manifest_field: "hooks/hooks.json"}
        if harness.server_hooks is not None and harness.server_hooks.manifest_field is not None
        else {}
    )
    user_config_fields = (
        {harness.user_config.manifest_field: {key: build_user_config_option(key) for key in plugin.user_settings}}
        if harness.user_config is not None and plugin.user_settings
        else {}
    )
    return {**hook_fields, **user_config_fields, "mcpServers": build_mcp_servers(catalog, harness, plugin, server)}
