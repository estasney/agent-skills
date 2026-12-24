import os
from collections.abc import Collection, Sequence
from pathlib import Path

from agent_skills_mcp.atlas.names import normalize


def list_disk_names(folder: Path) -> dict[str, list[str]] | None:
    try:
        listed = os.listdir(folder)
    except OSError:
        return None
    names: dict[str, list[str]] = {}
    for name in listed:
        names.setdefault(normalize(name), []).append(name)
    return names


def find_disk_name(folder: Path, name: str, names: dict[str, list[str]] | None) -> str:
    alike = [] if names is None else names.get(normalize(name), [])
    if not alike or name in alike:
        return name
    try:
        opened = (folder / name).lstat()
        return next((each for each in alike if os.path.samestat((folder / each).lstat(), opened)), name)
    except OSError:
        return name


def find_disk_paths(paths: Collection[Path]) -> dict[Path, Path]:
    names: dict[Path, dict[str, list[str]] | None] = {}
    found: dict[Path, Path] = {}
    for step in sorted({step for path in paths for step in (path, *path.parents)}, key=lambda each: len(each.parts)):
        if step == step.parent:
            found[step] = step
            continue
        folder = found[step.parent]
        if folder not in names:
            names[folder] = list_disk_names(folder)
        found[step] = folder / find_disk_name(folder, step.name, names[folder])
    return {path: found[path] for path in paths}


def list_shadowed(paths: Sequence[Path]) -> set[Path]:
    alike: dict[str, list[Path]] = {}
    for path in paths:
        alike.setdefault(normalize(str(path)), []).append(path)
    files: dict[Path, list[Path]] = {}
    for path, on_disk in find_disk_paths(
        [path for group in alike.values() if len(group) > 1 for path in group]
    ).items():
        files.setdefault(on_disk, []).append(path)
    return {
        path
        for on_disk, spellings in files.items()
        for path in spellings
        if path != (on_disk if on_disk in spellings else spellings[-1])
    }
