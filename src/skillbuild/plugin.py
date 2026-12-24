from collections.abc import Mapping
from pathlib import Path

from jinja2 import Environment

from skillbuild.models import Harness, Marketplace, Plugin
from skillbuild.output import write_json
from skillbuild.render import render_agent, render_skill
from skillbuild.server_files import build_server_fields, copy_server, write_hooks


def format_tool_prefix(harness: Harness, plugin: Plugin) -> str:
    return harness.variables.tool_prefix.replace("{plugin}", plugin.name)


def build_context(harness: Harness, plugin: Plugin) -> dict[str, object]:
    return {
        "harness": harness.name,
        **harness.variables.model_dump(),
        "tool_prefix": format_tool_prefix(harness, plugin),
        "subagent": harness.variables.subagent.replace("{plugin}", plugin.name),
        "models": harness.agents.models.model_dump(),
    }


def render_prose(env: Environment, catalog: Path, plugin_root: Path, harness: Harness, plugin: Plugin) -> None:
    context = build_context(harness, plugin)
    for name in plugin.skills:
        render_skill(env, catalog, name, plugin_root / "skills" / name, context)
    for name in plugin.agents:
        render_agent(
            env, catalog, name, plugin_root / harness.agents.directory / f"{name}{harness.agents.suffix}", context
        )


def build_manifest(
    marketplace: Marketplace, harness: Harness, plugin: Plugin, server_fields: Mapping[str, object]
) -> dict[str, object]:
    return {
        "name": plugin.name,
        "version": plugin.version,
        "description": plugin.description,
        "author": marketplace.author.model_dump(),
        "homepage": marketplace.homepage,
        **harness.manifest_fields,
        **server_fields,
    }


def build_plugin(
    env: Environment, catalog: Path, out: Path, marketplace: Marketplace, harness: Harness, plugin: Plugin
) -> None:
    plugin_root = out / harness.plugins_dir / plugin.name
    render_prose(env, catalog, plugin_root, harness, plugin)
    server_fields: dict[str, object] = {}
    if plugin.server is not None:
        copy_server(catalog, plugin_root, plugin.server)
        if harness.server_hooks is not None:
            write_hooks(env, plugin_root, harness.server_hooks)
        server_fields = build_server_fields(catalog, harness, plugin, plugin.server)
    write_json(plugin_root / harness.manifest, build_manifest(marketplace, harness, plugin, server_fields))
