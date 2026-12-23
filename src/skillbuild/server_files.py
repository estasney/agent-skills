import shutil
from pathlib import Path

from jinja2 import Environment

from skillbuild.bundles import copy_bundles, find_bundle_folders, list_server_projects
from skillbuild.models import Harness, McpConfig, Plugin, ServerUse, load_yaml
from skillbuild.output import write_json
from skillbuild.render import render_hooks
from skillbuild.user_config import build_user_config_option, build_user_settings_env


def build_mcp_servers(catalog: Path, harness: Harness, plugin: Plugin, server: ServerUse) -> dict[str, object]:
    config = load_yaml(McpConfig, catalog / "mcp.yaml")
    extra_env = (
        {} if harness.user_config is None else build_user_settings_env(harness.user_config, plugin.user_settings)
    )
    return {
        name.replace("{plugin}", plugin.name): entry.build_manifest_entry(
            harness.variables.plugin_root,
            server.tool_groups,
            find_bundle_folders(catalog, server),
            harness.result_limits,
            extra_env,
        )
        for name, entry in config.servers.items()
    }


def bundle_server(
    env: Environment, catalog: Path, harness: Harness, plugin: Plugin, server: ServerUse, plugin_root: Path
) -> dict[str, object]:
    """Copy the server and its hooks into the plugin and return the manifest fields that start it."""
    shutil.copytree(
        catalog / "server",
        plugin_root / "server",
        ignore=shutil.ignore_patterns(".venv", "__pycache__", "*.egg-info", ".pytest_cache"),
    )
    copy_bundles(catalog, server, plugin_root)
    hook_fields: dict[str, object] = {}
    if harness.server_hooks is not None:
        write_json(
            plugin_root / "hooks" / "hooks.json",
            render_hooks(env, harness.server_hooks.source, list_server_projects(catalog, server)),
        )
        if harness.server_hooks.manifest_field is not None:
            hook_fields[harness.server_hooks.manifest_field] = "hooks/hooks.json"
    user_config_fields = (
        {harness.user_config.manifest_field: {key: build_user_config_option(key) for key in plugin.user_settings}}
        if harness.user_config is not None and plugin.user_settings
        else {}
    )
    return {**hook_fields, **user_config_fields, "mcpServers": build_mcp_servers(catalog, harness, plugin, server)}
