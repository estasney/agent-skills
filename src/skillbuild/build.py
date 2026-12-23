import argparse
import json
import shutil
import sys
import tempfile
import tomllib
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Literal, get_args, get_origin

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pydantic import TypeAdapter

from agent_skills_mcp.models.settings import UserSettings
from agent_skills_mcp.settings import ToolGroup
from skillbuild.models import Bundle, Harness, Marketplace, McpConfig, Plugin, ServerUse, UserConfig, load_yaml, schemas
from skillbuild.tools import check_tool_names, read_tool_names


def load_plugin(catalog: Path, name: str) -> Plugin:
    path = catalog / "plugins" / f"{name}.yaml"
    if not path.is_file():
        raise FileNotFoundError(f"plugin {name!r} has no {path}")
    plugin = load_yaml(Plugin, path)
    if plugin.name != name:
        raise ValueError(f"{path} names plugin {plugin.name!r}, not {name!r}")
    return plugin


def load_harnesses(catalog: Path) -> list[Harness]:
    return [load_yaml(Harness, path) for path in sorted((catalog / "harnesses").glob("*.yaml"))]


def write_schemas(catalog: Path) -> None:
    for name, schema in schemas().items():
        write_json(catalog / "schemas" / name, schema)


def write_json(path: Path, data: Mapping[str, object] | Sequence[object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def skill_files(skill: Path) -> list[Path]:
    return sorted(
        path for path in skill.rglob("*") if path.is_file() and "__pycache__" not in path.relative_to(skill).parts
    )


def render_skill(env: Environment, catalog: Path, name: str, dest: Path, context: Mapping[str, object]) -> None:
    skill = catalog / "skills" / name
    if not (skill / "SKILL.md.j2").is_file() and not (skill / "SKILL.md").is_file():
        raise FileNotFoundError(f"skill {name!r} has no SKILL.md or SKILL.md.j2 in {skill}")
    for source in skill_files(skill):
        relative = source.relative_to(skill)
        match source.suffix:
            case ".j2":
                target = dest / relative.with_suffix("")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(
                    env.get_template(source.relative_to(catalog).as_posix()).render(context),
                    encoding="utf-8",
                )
            case _:
                target = dest / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)


def render_agent(env: Environment, catalog: Path, name: str, dest: Path, context: Mapping[str, object]) -> None:
    source = catalog / "agents" / f"{name}.md.j2"
    if not source.is_file():
        raise FileNotFoundError(f"subagent {name!r} has no {source}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(env.get_template(source.relative_to(catalog).as_posix()).render(context), encoding="utf-8")


def user_config_option(key: str) -> dict[str, object]:
    field = UserSettings.model_fields[key]
    match field.annotation, get_origin(field.annotation):
        case (annotation, _) if annotation is bool:
            kind_fields: dict[str, object] = {"type": "boolean"}
        case (annotation, origin) if origin is Literal:
            kind_fields = {"type": "string", "options": list(get_args(annotation))}
        case _:
            kind_fields = {"type": "string"}
    return {
        **kind_fields,
        "title": field.title,
        "description": field.description,
        "required": True,
        "default": field.default,
    }


def user_settings_env(user_config: UserConfig, keys: list[str]) -> dict[str, str]:
    return {f"AGENT_SKILLS_USER_SETTINGS__{key.upper()}": user_config.reference.replace("{key}", key) for key in keys}


def mcp_servers(catalog: Path, harness: Harness, plugin: Plugin, server: ServerUse) -> dict[str, object]:
    config = load_yaml(McpConfig, catalog / "mcp.yaml")
    extra_env = {} if harness.user_config is None else user_settings_env(harness.user_config, plugin.user_settings)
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


def group_bundles(catalog: Path, server: ServerUse) -> dict[str, tuple[Path, Bundle]]:
    config = tomllib.loads((catalog / "server" / "pyproject.toml").read_text(encoding="utf-8"))
    bundles = TypeAdapter(dict[str, Bundle]).validate_python(
        config.get("tool", {}).get("agent-skills-mcp", {}).get("bundles", {})
    )
    return {
        str(group): (origin, bundle)
        for group in server.tool_groups
        if (bundle := bundles.get(str(group))) is not None
        and (origin := (catalog / "server" / bundle.source).resolve()).is_dir()
    }


def shared_files(root: Path) -> dict[Path, Path]:
    catalog = root / "catalog"
    return {
        (origin / target).relative_to(root.resolve()): catalog / "server" / source
        for origin, bundle in group_bundles(catalog, ServerUse(tool_groups=list(ToolGroup))).values()
        for source, target in bundle.shared.items()
    }


def read_group_tools(catalog: Path, server: ServerUse) -> dict[str, list[str]]:
    return {
        group: read_tool_names(origin / bundle.tools.texts)
        for group, (origin, bundle) in group_bundles(catalog, server).items()
        if bundle.tools is not None
    }


def collect_name_files(catalog: Path) -> dict[Path, list[str]]:
    server = ServerUse(tool_groups=list(ToolGroup))
    tools = read_group_tools(catalog, server)
    return {
        Path("catalog/server") / bundle.tools.names: tools[group]
        for group, (_, bundle) in group_bundles(catalog, server).items()
        if bundle.tools is not None
    }


def list_generated_sources(root: Path) -> set[Path]:
    return shared_files(root).keys() | collect_name_files(root / "catalog").keys()


def find_bundle_folders(catalog: Path, server: ServerUse) -> dict[str, str]:
    return {group: f"server/{group}/{origin.name}" for group, (origin, _) in group_bundles(catalog, server).items()}


def list_server_projects(catalog: Path, server: ServerUse) -> list[str]:
    return ["server", *find_bundle_folders(catalog, server).values()]


def render_hooks(env: Environment, source: Path, projects: list[str]) -> dict[str, object]:
    text = env.get_template(source.as_posix()).render(projects=projects)
    return TypeAdapter(dict[str, object]).validate_json(text)


def bundle_groups(catalog: Path, server: ServerUse, plugin_root: Path) -> None:
    for group, (origin, bundle) in group_bundles(catalog, server).items():
        target = plugin_root / "server" / group / origin.name
        for name in bundle.include:
            if (origin / name).is_dir():
                shutil.copytree(origin / name, target / name, ignore=shutil.ignore_patterns("__pycache__"))
            else:
                target.mkdir(parents=True, exist_ok=True)
                shutil.copy2(origin / name, target / name)


def bundle_server(
    env: Environment, catalog: Path, harness: Harness, plugin: Plugin, server: ServerUse, plugin_root: Path
) -> dict[str, object]:
    """Copy the server and its hooks into the plugin and return the manifest fields that start it."""
    shutil.copytree(
        catalog / "server",
        plugin_root / "server",
        ignore=shutil.ignore_patterns(".venv", "__pycache__", "*.egg-info", ".pytest_cache"),
    )
    bundle_groups(catalog, server, plugin_root)
    hook_fields: dict[str, object] = {}
    if harness.server_hooks is not None:
        write_json(
            plugin_root / "hooks" / "hooks.json",
            render_hooks(env, harness.server_hooks.source, list_server_projects(catalog, server)),
        )
        if harness.server_hooks.manifest_field is not None:
            hook_fields[harness.server_hooks.manifest_field] = "hooks/hooks.json"
    user_config_fields = (
        {harness.user_config.manifest_field: {key: user_config_option(key) for key in plugin.user_settings}}
        if harness.user_config is not None and plugin.user_settings
        else {}
    )
    return {**hook_fields, **user_config_fields, "mcpServers": mcp_servers(catalog, harness, plugin, server)}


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


def build_harness(env: Environment, catalog: Path, out: Path, marketplace: Marketplace, harness: Harness) -> None:
    shutil.rmtree(out / harness.plugins_dir, ignore_errors=True)
    plugins = [load_plugin(catalog, name) for name in harness.plugins]
    for plugin in plugins:
        build_plugin(env, catalog, out, marketplace, harness, plugin)
    write_json(
        out / harness.marketplace,
        {
            "name": marketplace.name,
            "owner": {"name": marketplace.author.name},
            "plugins": [
                {
                    "name": plugin.name,
                    "source": f"./{(harness.plugins_dir / plugin.name).as_posix()}",
                    "description": plugin.description,
                    "version": plugin.version,
                }
                for plugin in plugins
            ],
        },
    )


def create_environment(catalog: Path) -> Environment:
    return Environment(
        loader=FileSystemLoader(catalog, encoding="utf-8"),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def build(root: Path, out: Path) -> list[Harness]:
    catalog = root / "catalog"
    env = create_environment(catalog)
    write_schemas(out / "catalog")
    for target, source in shared_files(root).items():
        (out / target).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, out / target)
    for target, names in collect_name_files(catalog).items():
        write_json(out / target, names)
    marketplace = load_yaml(Marketplace, catalog / "marketplace.yaml")
    harnesses = load_harnesses(catalog)
    for harness in harnesses:
        build_harness(env, catalog, out, marketplace, harness)
    return harnesses


def generated_files(base: Path, harnesses: list[Harness], copied: Collection[Path]) -> dict[Path, bytes]:
    plugin_files = {
        path.relative_to(base): path.read_bytes()
        for harness in harnesses
        if (base / harness.plugins_dir).is_dir()
        for path in (base / harness.plugins_dir).rglob("*")
        if path.is_file() and not {".venv", "__pycache__"} & set(path.relative_to(base).parts)
    }
    marketplace_files = {
        harness.marketplace: (base / harness.marketplace).read_bytes()
        for harness in harnesses
        if (base / harness.marketplace).is_file()
    }
    schema_files = {
        Path("catalog/schemas") / name: (base / "catalog/schemas" / name).read_bytes()
        for name in schemas()
        if (base / "catalog/schemas" / name).is_file()
    }
    copies = {path: (base / path).read_bytes() for path in copied if (base / path).is_file()}
    return plugin_files | marketplace_files | schema_files | copies


def check(root: Path) -> list[str]:
    """Build into a temporary directory and list the paths that differ from the committed output."""
    copied = list_generated_sources(root)
    with tempfile.TemporaryDirectory() as tmp:
        harnesses = build(root, Path(tmp))
        expected = generated_files(Path(tmp), harnesses, copied)
    actual = generated_files(root, harnesses, copied)
    return sorted(str(path) for path in expected.keys() | actual.keys() if expected.get(path) != actual.get(path))


def main() -> None:
    parser = argparse.ArgumentParser(description="Render each harness's plugin from the shared skill catalog.")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository root (default: current directory)")
    parser.add_argument("--check", action="store_true", help="fail if the committed output is out of date")
    args = parser.parse_args()
    root: Path = args.root
    check_only: bool = args.check
    match check_only:
        case True:
            stale = check(root)
            if stale:
                print("Out of date. Run `make build` and commit the result:", *stale, sep="\n  ", file=sys.stderr)
                sys.exit(1)
            print("Generated output is up to date.")
        case False:
            for harness in build(root, root):
                print(f"{harness.name}: {', '.join(harness.plugins)} -> {harness.plugins_dir}")
