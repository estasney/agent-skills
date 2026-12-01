"""Render each harness's plugin from the shared skill catalog.

Every skill lives once in `catalog/skills/<name>/`. A file that ends in `.j2` is a
Jinja template rendered with the harness's variables; every other file is copied
as is. Each harness in `catalog/harnesses/` names its skills, its plugin
directory, and where its manifest and marketplace files go.
"""

import argparse
import json
import shutil
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined


@dataclass(frozen=True)
class Plugin:
    name: str
    marketplace: str
    version: str
    description: str
    homepage: str
    author: dict[str, str]


@dataclass(frozen=True)
class Harness:
    name: str
    plugin_dir: Path
    manifest: Path
    marketplace: Path
    skills: list[str]
    manifest_fields: dict[str, Any]
    variables: dict[str, Any]


def load_plugin(catalog: Path) -> Plugin:
    return Plugin(**tomllib.loads((catalog / "plugin.toml").read_text()))


def load_harnesses(catalog: Path) -> list[Harness]:
    return [
        Harness(
            name=data["name"],
            plugin_dir=Path(data["plugin_dir"]),
            manifest=Path(data["manifest"]),
            marketplace=Path(data["marketplace"]),
            skills=data["skills"],
            manifest_fields=data.get("manifest_fields", {}),
            variables=data.get("variables", {}),
        )
        for data in (tomllib.loads(path.read_text()) for path in sorted((catalog / "harnesses").glob("*.toml")))
    ]


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def skill_files(skill: Path) -> list[Path]:
    return sorted(
        path for path in skill.rglob("*") if path.is_file() and "__pycache__" not in path.relative_to(skill).parts
    )


def render_skill(env: Environment, skills_root: Path, name: str, dest: Path, context: dict[str, Any]) -> None:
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


def mcp_servers(catalog: Path, harness: Harness) -> dict[str, Any]:
    """Load `catalog/mcp.toml` with `{plugin_root}` replaced by the harness's plugin root variable."""
    path = catalog / "mcp.toml"
    if not path.is_file():
        return {}
    text = path.read_text().replace("{plugin_root}", harness.variables["plugin_root"])
    return tomllib.loads(text)


def copy_server(catalog: Path, plugin_root: Path) -> None:
    source = catalog / "server"
    if source.is_dir():
        shutil.copytree(
            source,
            plugin_root / "server",
            ignore=shutil.ignore_patterns(".venv", "__pycache__", "*.egg-info", ".pytest_cache"),
        )


def build_harness(env: Environment, catalog: Path, out: Path, plugin: Plugin, harness: Harness) -> None:
    plugin_root = out / harness.plugin_dir
    shutil.rmtree(plugin_root, ignore_errors=True)
    context = {"harness": harness.name, **harness.variables}
    for name in harness.skills:
        render_skill(env, catalog / "skills", name, plugin_root / "skills" / name, context)
    copy_server(catalog, plugin_root)
    servers = mcp_servers(catalog, harness)
    write_json(
        plugin_root / harness.manifest,
        {
            "name": plugin.name,
            "version": plugin.version,
            "description": plugin.description,
            "author": plugin.author,
            "homepage": plugin.homepage,
            **harness.manifest_fields,
            **({"mcpServers": servers} if servers else {}),
        },
    )
    write_json(
        out / harness.marketplace,
        {
            "name": plugin.marketplace,
            "owner": {"name": plugin.author["name"]},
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
    return plugin_files | marketplace_files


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
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository root (default: current directory)")
    parser.add_argument("--check", action="store_true", help="fail if the committed output is out of date")
    args = parser.parse_args()
    match args.check:
        case True:
            stale = check(args.root)
            if stale:
                print("Out of date. Run `uv run skillbuild` and commit the result:", *stale, sep="\n  ", file=sys.stderr)
                sys.exit(1)
            print("Generated output is up to date.")
        case False:
            for harness in build(args.root, args.root):
                print(f"{harness.name}: {len(harness.skills)} skills -> {harness.plugin_dir}")
