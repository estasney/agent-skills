import argparse
import re
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Literal

from skillbuild.catalog import load_harnesses, load_plugin

type Part = Literal["major", "minor", "patch"]


def is_used(parts: tuple[str, ...], plugin_groups: frozenset[str], all_groups: frozenset[str]) -> bool:
    """A server file below a folder named after a tool group counts only for a plugin that turns that group on."""
    owners = {part for part in parts[1:-1] if part in all_groups} if parts[:1] == ("server",) else set[str]()
    return not owners or bool(owners & plugin_groups)


def list_changed_plugins(
    paths: Iterable[str], plugins_dirs: list[Path], tool_groups: Mapping[str, frozenset[str]] | None = None
) -> list[str]:
    """Name each plugin with a changed path that it uses below its folder in any plugins directory."""
    groups: Mapping[str, frozenset[str]] = tool_groups or {}
    all_groups = frozenset(group for plugin_groups in groups.values() for group in plugin_groups)
    relative = (
        Path(path).relative_to(directory).parts
        for path in paths
        for directory in plugins_dirs
        if Path(path).is_relative_to(directory)
    )
    return sorted(
        {
            parts[0]
            for parts in relative
            if len(parts) > 1 and is_used(parts[1:], groups.get(parts[0], frozenset[str]()), all_groups)
        }
    )


def bump_version(version: str, part: Part) -> str:
    """Raise one part of a semantic version and reset the parts after it."""
    major, minor, patch = (int(number) for number in version.split("."))
    match part:
        case "major":
            return f"{major + 1}.0.0"
        case "minor":
            return f"{major}.{minor + 1}.0"
        case "patch":
            return f"{major}.{minor}.{patch + 1}"


def bump_plugin_file(path: Path, part: Part) -> tuple[str, str]:
    """Rewrite the `version:` line of a plugin file in place. Return the old and new version."""
    text = path.read_text(encoding="utf-8")
    found = re.search(r"^version: *(\S+) *$", text, re.MULTILINE)
    if found is None:
        raise ValueError(f"{path} has no version line")
    old = found.group(1)
    new = bump_version(old, part)
    path.write_text(text[: found.start(1)] + new + text[found.end(1) :], encoding="utf-8")
    return old, new


def bump_plugins() -> None:
    parser = argparse.ArgumentParser(
        description="Bump each plugin whose built files are among the changed paths read from stdin, one per line."
    )
    parser.add_argument("part", choices=["major", "minor", "patch"], help="version part to raise")
    parser.add_argument(
        "--root", type=Path, default=Path.cwd(), help="repository root, by default the current directory"
    )
    args = parser.parse_args()
    part: Part = args.part
    root: Path = args.root
    catalog = root / "catalog"
    harnesses = load_harnesses(catalog)
    known = {plugin for harness in harnesses for plugin in harness.plugins}
    paths = [line.strip() for line in sys.stdin if line.strip()]
    tool_groups = {
        plugin.name: frozenset(str(group) for group in plugin.server.tool_groups) if plugin.server else frozenset[str]()
        for plugin in (load_plugin(catalog, name) for name in sorted(known))
    }
    changed = list_changed_plugins(paths, [harness.plugins_dir for harness in harnesses], tool_groups)
    for plugin in (name for name in changed if name in known):
        old, new = bump_plugin_file(catalog / "plugins" / f"{plugin}.yaml", part)
        print(plugin, old, new)
