from pathlib import Path

from jinja2 import Environment

from agent_skills_mcp.models.settings import UserSettings
from skillbuild.group_files import read_group_tools
from skillbuild.models import Harness, Marketplace, Plugin
from skillbuild.output import write_json
from skillbuild.render import render_agent, render_skill
from skillbuild.server_files import bundle_server
from skillbuild.tools import check_tool_names


def list_prose_files(plugin_root: Path, harness: Harness) -> list[Path]:
    return sorted(
        path for folder in ("skills", harness.agents.directory) for path in (plugin_root / folder).rglob("*.md")
    )


def build_plugin(
    env: Environment, catalog: Path, out: Path, marketplace: Marketplace, harness: Harness, plugin: Plugin
) -> None:
    plugin_root = out / harness.plugins_dir / plugin.name
    tool_prefix = harness.variables.tool_prefix.replace("{plugin}", plugin.name)
    context = {
        "harness": harness.name,
        **harness.variables.model_dump(),
        "tool_prefix": tool_prefix,
        "subagent": harness.variables.subagent.replace("{plugin}", plugin.name),
        "models": harness.agents.models.model_dump(),
    }
    for name in plugin.skills:
        render_skill(env, catalog, name, plugin_root / "skills" / name, context)
    for name in plugin.agents:
        render_agent(
            env, catalog, name, plugin_root / harness.agents.directory / f"{name}{harness.agents.suffix}", context
        )
    if plugin.server is not None:
        for group, names in read_group_tools(catalog, plugin.server).items():
            check_tool_names(
                list_prose_files(plugin_root, harness), tool_prefix, group, names, UserSettings.model_fields
            )
    server_fields = (
        {} if plugin.server is None else bundle_server(env, catalog, harness, plugin, plugin.server, plugin_root)
    )
    write_json(
        plugin_root / harness.manifest,
        {
            "name": plugin.name,
            "version": plugin.version,
            "description": plugin.description,
            "author": marketplace.author.model_dump(),
            "homepage": marketplace.homepage,
            **harness.manifest_fields,
            **server_fields,
        },
    )
