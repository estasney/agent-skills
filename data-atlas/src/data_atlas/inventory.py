import hashlib
import os
import subprocess
from collections import Counter
from enum import StrEnum
from pathlib import Path

from pathspec import GitIgnoreSpec
from pydantic import BaseModel, ConfigDict


class Reason(StrEnum):
    SOURCE = "source"
    DOC = "doc"
    CONFIG = "config"
    DATA = "data"
    GENERATED = "generated"
    VENDORED = "vendored"
    TEST_DATA = "test-data"
    UNKNOWN = "unknown"


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Row(Closed):
    entry: str
    reason: Reason | None = None


class Tag(Closed):
    entry: str
    reason: Reason


class Checked(Closed):
    done: bool
    missing: list[str]
    extra: list[str]
    repeated: list[str]


class Stored(Closed):
    location: str
    rows: list[Row]


type Rules = list[tuple[Path, GitIgnoreSpec]]


def ignored(path: Path, rules: Rules, *, folder: bool) -> bool:
    decided = None
    for base, spec in rules:
        inside = path.relative_to(base).as_posix()
        match spec.check_file(f"{inside}/" if folder else inside).include:
            case None:
                pass
            case verdict:
                decided = verdict
    return decided is True


class GitRefused(RuntimeError):
    pass


def git(location: Path, *args: str) -> bytes:
    try:
        done = subprocess.run(["git", "-C", str(location), *args], capture_output=True, check=False)
    except FileNotFoundError as missing:
        raise GitRefused(f"{location} is in a git repository and git is not installed") from missing
    match done.returncode:
        case 0:
            return done.stdout
        case code:
            raise GitRefused(f"git refused {location} (exit {code}): {done.stderr.decode().strip()}")


def on_disk(path: Path) -> bool:
    return path.is_symlink() or path.is_file()


def tracked(location: Path) -> list[str]:
    git(location, "rev-parse", "--show-toplevel")
    listed = git(location, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return sorted({entry for entry in listed.decode().split("\0") if entry and on_disk(location / entry)})


def walked(location: Path) -> list[str]:
    found: list[str] = []
    rules_at: dict[Path, Rules] = {}
    for top, folders, files in os.walk(location):
        here = Path(top)
        inherited = rules_at.get(here.parent, []) if here != location else []
        gitignore = here / ".gitignore"
        rules = (
            [*inherited, (here, GitIgnoreSpec.from_lines(gitignore.read_text().splitlines()))]
            if gitignore.is_file()
            else inherited
        )
        rules_at[here] = rules
        folders[:] = sorted(name for name in folders if name != ".git" and not ignored(here / name, rules, folder=True))
        found += [
            (here / name).relative_to(location).as_posix()
            for name in files
            if not ignored(here / name, rules, folder=False)
        ]
    return sorted(found)


def listing(location: Path) -> list[str]:
    match [folder for folder in (location, *location.parents) if (folder / ".git").exists()]:
        case []:
            return walked(location)
        case _:
            return tracked(location)


def resolved(location: Path) -> Path:
    return location.expanduser().resolve()


def store_path(workspace: Path, location: Path) -> Path:
    key = hashlib.sha256(str(resolved(location)).encode()).hexdigest()[:16]
    return workspace / "inventories" / f"{key}.json"


def load(workspace: Path, location: Path) -> Stored:
    return Stored.model_validate_json(store_path(workspace, location).read_text())


def save(workspace: Path, stored: Stored) -> None:
    path = store_path(workspace, Path(stored.location))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(stored.model_dump_json(indent=1))


def survey(workspace: Path, location: Path) -> list[Row]:
    root = resolved(location)
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    if store_path(workspace, root).exists():
        raise FileExistsError(f"already surveyed: {root}")
    rows = [Row(entry=entry) for entry in listing(root)]
    save(workspace, Stored(location=str(root), rows=rows))
    return rows


def tag(workspace: Path, location: Path, tags: list[Tag]) -> Checked:
    stored = load(workspace, location)
    blank = {row.entry for row in stored.rows if row.reason is None}
    times = Counter(each.entry for each in tags)
    repeated = sorted(entry for entry, count in times.items() if count > 1)
    filled = {each.entry: each.reason for each in tags if each.entry in blank and times[each.entry] == 1}
    rows = [row.model_copy(update={"reason": filled.get(row.entry, row.reason)}) for row in stored.rows]
    save(workspace, stored.model_copy(update={"rows": rows}))
    missing = [row.entry for row in rows if row.reason is None]
    return Checked(
        done=not missing,
        missing=missing,
        extra=sorted({each.entry for each in tags} - blank),
        repeated=repeated,
    )
