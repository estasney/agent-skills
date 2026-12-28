import hashlib
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import assert_never


@dataclass(frozen=True)
class FileContent:
    """
    What a file holds. `text` is None when the bytes are not UTF-8 text.
    Bytes with a NUL byte are not text: SQLite ends a text at that byte, so the database cannot cut such a text.
    """

    hash: str
    text: str | None


class UnreadFile(Enum):
    missing = "missing"
    unreadable = "unreadable"


@dataclass(frozen=True)
class FilesRead:
    """The content of each path that is a file, and the paths that this server cannot open."""

    contents: Mapping[Path, FileContent]
    unopened: Sequence[Path]


def list_unignored_files(location: Path) -> list[Path]:
    """The files below a folder that git does not ignore. A folder outside a repository has only its own ignore files."""
    others = ("ls-files", "-z", "--others", "--exclude-standard")
    listed = subprocess.run(["git", "-C", location, *others, "--cached"], capture_output=True, check=False)
    if listed.returncode != 0:
        with tempfile.TemporaryDirectory() as scratch:
            subprocess.run(["git", "init", "--quiet", "--bare", scratch], capture_output=True, check=True)
            listed = subprocess.run(
                ["git", "-C", location, f"--git-dir={scratch}", f"--work-tree={location}", *others],
                capture_output=True,
                check=True,
            )
    return [location / name for name in listed.stdout.decode().split("\0")[:-1]]


def read_file_contents(paths: Sequence[Path]) -> FilesRead:
    contents: dict[Path, FileContent] = {}
    unopened: list[Path] = []
    for path in paths:
        match read_file_content(path):
            case FileContent() as content:
                contents[path] = content
            case UnreadFile.unreadable:
                unopened.append(path)
            case UnreadFile.missing:
                pass
            case _ as never:
                assert_never(never)
    return FilesRead(contents=contents, unopened=unopened)


def read_file_content(path: Path) -> FileContent | UnreadFile:
    try:
        data = path.read_bytes()
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        return UnreadFile.missing
    except OSError:
        return UnreadFile.unreadable
    try:
        text = None if b"\0" in data else data.decode()
    except UnicodeDecodeError:
        text = None
    return FileContent(hash=hashlib.sha256(data).hexdigest(), text=text)
