import subprocess
from collections.abc import Mapping
from pathlib import Path
from threading import Event

import pytest

from agent_skills_mcp.atlas.inventory import git
from agent_skills_mcp.atlas.models.inventory import Checked
from agent_skills_mcp.atlas.settings import Settings

from .tools import build_settings, survey_location


def encode_content(content: str | bytes) -> bytes:
    match content:
        case str():
            return content.encode()
        case bytes():
            return content


def write_files(root: Path, contents: Mapping[str, str | bytes]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name, content in contents.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(encode_content(content))
    return root


def write_pair(root: Path, contents: Mapping[str, str | bytes]) -> Path:
    """Write files whose names some disks treat as one. On such a disk the test skips."""
    write_files(root, contents)
    kept = [path for path in root.rglob("*") if path.is_file()]
    if len(kept) < len(contents):
        pytest.skip(f"This disk keeps {len(kept)} files for the names {sorted(contents)}")
    return root


def create_location(folder: Path, contents: Mapping[str, str | bytes], **chosen: object) -> tuple[Settings, Path]:
    return build_settings(folder / "atlas.sqlite3", **chosen), write_files(folder / "repo", contents)


def survey_files(folder: Path, contents: Mapping[str, str | bytes], **chosen: object) -> tuple[Settings, Path]:
    settings, location = create_location(folder, contents, **chosen)
    survey_location(settings, str(location))
    return settings, location


def run_git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def build_checked(missing: list[str], unopened: list[str], extra: list[str]) -> Checked:
    return Checked(done=not missing, missing=missing, extra=extra, repeated=[], unopened=unopened)


def hold_first_listing(monkeypatch: pytest.MonkeyPatch, limit: float) -> tuple[Event, Event]:
    """Hold the first survey after it listed the disk. It sets the first event then, and goes on at the second."""
    listed, released = Event(), Event()
    original = git.find_listing

    def hold_listing(location: Path) -> git.Listing:
        found = original(location)
        if not listed.is_set():
            listed.set()
            assert released.wait(limit)
        return found

    monkeypatch.setattr(git, "find_listing", hold_listing)
    return listed, released
