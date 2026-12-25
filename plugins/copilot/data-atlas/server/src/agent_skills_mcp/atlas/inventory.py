import hashlib
import subprocess
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import assert_never

from sqlalchemy.orm import Session

from agent_skills_mcp.atlas import models, tables
from agent_skills_mcp.atlas.queries.files import select_files
from agent_skills_mcp.atlas.settings import Settings


@dataclass(frozen=True)
class Content:
    """What a file holds. `text` is empty when the bytes are not UTF-8 text."""

    hash: str
    text: str


class Unread(Enum):
    missing = "missing"
    unreadable = "unreadable"


def survey_location(session: Session, settings: Settings, location: Path) -> models.Survey:
    """Bring the inventory in line with the files at a location. Each content that is new is cut into ranges."""
    contents, unopened = read_files(list_files(location))
    known = {Path(file.path): file for file in session.scalars(select_files(location))}
    for path in known.keys() - contents.keys():
        known[path].listed = False
    for path, content in contents.items():
        match known.get(path):
            case None:
                entity = tables.Entity(label=str(path), description="file in the inventory")
                entity.add_name(path.name)
                session.add(
                    tables.File(
                        entity=entity,
                        path=str(path),
                        hash=content.hash,
                        listed=True,
                        ranges=cut_ranges(content, settings.range_max),
                    )
                )
            case tables.File(hash=content.hash) as file:
                file.listed = True
            case tables.File() as file:
                if content.hash not in {earlier.hash for earlier in file.ranges}:
                    file.ranges += cut_ranges(content, settings.range_max)
                file.hash = content.hash
                file.listed = True
            case _ as never:
                assert_never(never)
    return models.Survey(
        untagged=list_untagged(session, location),
        unopened=[path.relative_to(location).as_posix() for path in unopened],
    )


def list_files(location: Path) -> list[Path]:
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


def read_files(paths: Sequence[Path]) -> tuple[dict[Path, Content], list[Path]]:
    """The content of each path that is a file, and the paths that this server cannot open."""
    contents: dict[Path, Content] = {}
    unopened: list[Path] = []
    for path in paths:
        match read_file(path):
            case Content() as content:
                contents[path] = content
            case Unread.unreadable:
                unopened.append(path)
            case Unread.missing:
                pass
            case _ as never:
                assert_never(never)
    return contents, unopened


def read_file(path: Path) -> Content | Unread:
    try:
        data = path.read_bytes()
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        return Unread.missing
    except OSError:
        return Unread.unreadable
    try:
        text = data.decode()
    except UnicodeDecodeError:
        text = ""
    return Content(hash=hashlib.sha256(data).hexdigest(), text=text)


def cut_ranges(content: Content, size: int) -> list[tables.Range]:
    """Ranges that cover the text. Each one ends at its last line end within the size. A longer line is cut at the size."""
    ranges: list[tables.Range] = []
    start = 0
    while start < len(content.text):
        stop = min(start + size, len(content.text))
        if stop < len(content.text) and (line_end := content.text.rfind("\n", start, stop)) >= 0:
            stop = line_end + 1
        ranges.append(
            tables.Range(
                hash=content.hash,
                start=start,
                line=content.text.count("\n", 0, start) + 1,
                text=content.text[start:stop],
            )
        )
        start = stop
    return ranges


def tag_files(session: Session, location: Path, tags: Sequence[models.Tag]) -> models.Checked:
    listed = {
        Path(file.path).relative_to(location).as_posix(): file
        for file in session.scalars(select_files(location).where(tables.File.listed))
    }
    unknown: list[str] = []
    for tag in tags:
        match listed.get(tag.entry):
            case None:
                unknown.append(tag.entry)
            case tables.File() as file:
                file.reason = tag.reason
            case _ as never:
                assert_never(never)
    return models.Checked(untagged=list_untagged(session, location), unknown=unknown)


def list_untagged(session: Session, location: Path) -> list[str]:
    untagged = select_files(location).where(tables.File.listed, tables.File.reason.is_(None))
    return [Path(file.path).relative_to(location).as_posix() for file in session.scalars(untagged)]
