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


def git(location: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", "-C", str(location), *args], capture_output=True, check=False)


def tracked(location: Path) -> list[str] | None:
    match git(location, "rev-parse", "--is-inside-work-tree"):
        case subprocess.CompletedProcess(returncode=0, stdout=b"true\n"):
            pass
        case _:
            return None
    listed = git(location, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    listed.check_returncode()
    return sorted({entry for entry in listed.stdout.decode().split("\0") if entry})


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
    match tracked(location):
        case None:
            return walked(location)
        case entries:
            return entries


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
