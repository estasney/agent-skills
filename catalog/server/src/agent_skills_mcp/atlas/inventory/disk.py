import hashlib
import os
import stat
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from agent_skills_mcp.atlas.entities.names import normalize
from agent_skills_mcp.atlas.models.inventory import State


@dataclass(frozen=True)
class Content:
    hash: str
    text: str | None


def decode_text(data: bytes) -> str | None:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def read_file(path: Path) -> Content | Literal[State.MISSING, State.UNREADABLE]:
    try:
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            return Content(hash=hashlib.sha256(os.fsencode(os.readlink(path))).hexdigest(), text=None)
        if not stat.S_ISREG(mode):
            return State.MISSING
        data = path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return State.MISSING
    except OSError:
        return State.UNREADABLE
    return Content(hash=hashlib.sha256(data).hexdigest(), text=decode_text(data))


def read_version(path: Path, content_hash: str) -> str | Literal[State.CHANGED, State.MISSING, State.UNREADABLE]:
    match read_file(path):
        case Content(hash=found, text=str(text)) if found == content_hash:
            return text
        case Content():
            return State.CHANGED
        case state:
            return state


def find_state(path: Path) -> Literal[State.UNLISTED, State.MISSING, State.UNREADABLE]:
    try:
        mode = path.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return State.MISSING
    except OSError:
        return State.UNREADABLE
    return State.UNLISTED if stat.S_ISREG(mode) or stat.S_ISLNK(mode) else State.MISSING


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
