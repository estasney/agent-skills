import hashlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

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
