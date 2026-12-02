"""Render each harness's plugin from the shared skill catalog.

Every skill lives once in `catalog/skills/<name>/`. A file that ends in `.j2` is a
Jinja template rendered with the harness's variables; every other file is copied
as is. Each harness file in `catalog/harnesses/` names its skills, its plugin
directory, and where its manifest and marketplace files go.
"""

import argparse
import json
import shutil
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from skillbuild.models import Harness, McpConfig, Plugin, load_yaml, schemas


def load_plugin(catalog: Path) -> Plugin:
    return load_yaml(Plugin, catalog / "plugin.yaml")


def load_harnesses(catalog: Path) -> list[Harness]:
    return [load_yaml(Harness, path) for path in sorted((catalog / "harnesses").glob("*.yaml"))]


def write_schemas(catalog: Path) -> None:
    for name, schema in schemas().items():
        write_json(catalog / "schemas" / name, schema)


def write_json(path: Path, data: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def skill_files(skill: Path) -> list[Path]:
    return sorted(
        path for path in skill.rglob("*") if path.is_file() and "__pycache__" not in path.relative_to(skill).parts
    )


def render_skill(env: Environment, skills_root: Path, name: str, dest: Path, context: Mapping[str, object]) -> None:
    skill = skills_root / name
    if not (skill / "SKILL.md.j2").is_file() and not (skill / "SKILL.md").is_file():
        raise FileNotFoundError(f"skill {name!r} has no SKILL.md or SKILL.md.j2 in {skill}")
    for source in skill_files(skill):
        relative = source.relative_to(skill)
        match source.suffix:
            case ".j2":
                target = dest / relative.with_suffix("")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(env.get_template(source.relative_to(skills_root).as_posix()).render(context))
            case _:
                target = dest / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)


def mcp_servers(catalog: Path, harness: Harness) -> dict[str, object]:
    """Load `catalog/mcp.yaml` for one harness."""
    path = catalog / "mcp.yaml"
    if not path.is_file():
        return {}
    config = load_yaml(McpConfig, path)
    return {name: server.for_harness(harness.variables.plugin_root) for name, server in config.servers.items()}


def copy_bundles(catalog: Path, plugin: Plugin, plugin_root: Path) -> None:
    for bundle in plugin.bundles:
        shutil.copytree(
            catalog / bundle,
            plugin_root / bundle,
            ignore=shutil.ignore_patterns(".venv", "__pycache__", "*.egg-info", ".pytest_cache"),
        )


def write_hooks(catalog: Path, harness: Harness, plugin_root: Path) -> None:
    if harness.hooks is not None:
        write_json(plugin_root / "hooks" / "hooks.json", json.loads((catalog / harness.hooks).read_text()))


def build_harness(env: Environment, catalog: Path, out: Path, plugin: Plugin, harness: Harness) -> None:
    plugin_root = out / harness.plugin_dir
    shutil.rmtree(plugin_root, ignore_errors=True)
    context = {"harness": harness.name, **harness.variables.model_dump()}
    for name in harness.skills:
        render_skill(env, catalog / "skills", name, plugin_root / "skills" / name, context)
    copy_bundles(catalog, plugin, plugin_root)
    write_hooks(catalog, harness, plugin_root)
    servers = mcp_servers(catalog, harness)
    write_json(
        plugin_root / harness.manifest,
        {
            "name": plugin.name,
            "version": plugin.version,
            "description": plugin.description,
            "author": plugin.author.model_dump(),
            "homepage": plugin.homepage,
            **harness.manifest_fields,
            **({"mcpServers": servers} if servers else {}),
        },
    )
    write_json(
        out / harness.marketplace,
        {
            "name": plugin.marketplace,
            "owner": {"name": plugin.author.name},
            "plugins": [
                {
                    "name": plugin.name,
                    "source": f"./{harness.plugin_dir.as_posix()}",
                    "description": plugin.description,
                    "version": plugin.version,
                }
            ],
        },
    )


def build(root: Path, out: Path) -> list[Harness]:
    catalog = root / "catalog"
    env = Environment(
        loader=FileSystemLoader(catalog / "skills"),
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    write_schemas(out / "catalog")
    plugin = load_plugin(catalog)
    harnesses = load_harnesses(catalog)
    for harness in harnesses:
        build_harness(env, catalog, out, plugin, harness)
    return harnesses


def generated_files(base: Path, harnesses: list[Harness]) -> dict[Path, bytes]:
    plugin_files = {
        path.relative_to(base): path.read_bytes()
        for harness in harnesses
        if (base / harness.plugin_dir).is_dir()
        for path in (base / harness.plugin_dir).rglob("*")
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
    return plugin_files | marketplace_files | schema_files


def check(root: Path) -> list[str]:
    """Build into a temporary directory and list the paths that differ from the committed output."""
    with tempfile.TemporaryDirectory() as tmp:
        harnesses = build(root, Path(tmp))
        expected = generated_files(Path(tmp), harnesses)
    actual = generated_files(root, harnesses)
    return sorted(
        str(path) for path in expected.keys() | actual.keys() if expected.get(path) != actual.get(path)
    )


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
                print(f"{harness.name}: {len(harness.skills)} skills -> {harness.plugin_dir}")
