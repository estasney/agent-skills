import argparse
import re
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from skillbuild.build import load_harnesses

type Part = Literal["major", "minor", "patch"]


def list_changed_plugins(paths: Iterable[str], plugins_dirs: list[Path]) -> list[str]:
    """Name each plugin with a changed path below its folder in any plugins directory."""
    return sorted(
        {
            Path(path).relative_to(directory).parts[0]
            for path in paths
            for directory in plugins_dirs
            if Path(path).is_relative_to(directory) and len(Path(path).relative_to(directory).parts) > 1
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


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Bump each plugin whose built files are among the changed paths read from stdin, one per line."
    )
    parser.add_argument("part", choices=["major", "minor", "patch"], help="version part to raise")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository root (default: current directory)")
    args = parser.parse_args()
    part: Part = args.part
    root: Path = args.root
    catalog = root / "catalog"
    harnesses = load_harnesses(catalog)
    known = {plugin for harness in harnesses for plugin in harness.plugins}
    paths = [line.strip() for line in sys.stdin if line.strip()]
    changed = list_changed_plugins(paths, [harness.plugins_dir for harness in harnesses])
    for plugin in (name for name in changed if name in known):
        old, new = bump_plugin_file(catalog / "plugins" / f"{plugin}.yaml", part)
        print(plugin, old, new)
