import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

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


def block_read(file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    read_bytes = Path.read_bytes

    def refuse(path: Path) -> bytes:
        if path == file:
            raise PermissionError(path)
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", refuse)
