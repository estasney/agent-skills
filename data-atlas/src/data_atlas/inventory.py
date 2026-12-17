import hashlib
import os
import subprocess
import tempfile
from collections import Counter
from enum import StrEnum
from pathlib import Path

from filelock import FileLock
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


class GitRefused(RuntimeError):
    pass


def run_git(location: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            [
                "git",
                "-c",
                f"core.excludesFile={os.devnull}",
                *[arg for folder in (location, *location.parents) for arg in ("-c", f"safe.directory={folder}")],
                "-C",
                str(location),
                *args,
            ],
            capture_output=True,
            check=False,
            env={
                **{key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
                "LC_ALL": "C",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
            },
        )
    except FileNotFoundError as missing:
        raise GitRefused(f"git is not installed; cannot list {location}") from missing


def refused(location: Path, done: subprocess.CompletedProcess[bytes]) -> GitRefused:
    return GitRefused(f"git refused {location} (exit {done.returncode}): {done.stderr.decode().strip()}")


def git(location: Path, *args: str) -> bytes:
    match run_git(location, *args):
        case subprocess.CompletedProcess(returncode=0, stdout=out):
            return out
        case done:
            raise refused(location, done)


def in_repository(location: Path) -> bool:
    match run_git(location, "rev-parse", "--is-inside-work-tree"):
        case subprocess.CompletedProcess(returncode=0):
            return True
        case subprocess.CompletedProcess(stderr=err) if any(
            answer in err
            for answer in (
                b"not a git repository",
                b"does not point to a valid repository",
                b"invalid gitfile format",
                b"no path in gitfile",
            )
        ):
            return False
        case done:
            raise refused(location, done)


def on_disk(path: Path) -> bool:
    return path.is_symlink() or path.is_file()


def kept(location: Path, listed: bytes) -> list[str]:
    return sorted({entry for entry in listed.decode().split("\0") if entry and on_disk(location / entry)})


def tracked(location: Path) -> list[str]:
    return kept(location, git(location, "ls-files", "-z", "--cached", "--others", "--exclude-per-directory=.gitignore"))


def untracked(location: Path) -> list[str]:
    with tempfile.TemporaryDirectory() as scratch:
        git(Path(scratch), "init", "-q", "--bare", ".")
        listed = git(
            location,
            f"--git-dir={scratch}",
            f"--work-tree={location}",
            "ls-files",
            "-z",
            "--others",
            "--exclude-per-directory=.gitignore",
        )
    return kept(location, listed)


def listing(location: Path) -> list[str]:
    return tracked(location) if in_repository(location) else untracked(location)


def resolved(location: Path) -> Path:
    return location.expanduser().resolve()


def store_folder(workspace: Path) -> Path:
    return resolved(workspace) / "inventories"


def store_path(workspace: Path, location: Path) -> Path:
    key = hashlib.sha256(str(resolved(location)).encode()).hexdigest()[:16]
    return store_folder(workspace) / f"{key}.json"


def load(workspace: Path, location: Path) -> Stored:
    return Stored.model_validate_json(store_path(workspace, location).read_text())


def save(workspace: Path, stored: Stored) -> None:
    path = store_path(workspace, Path(stored.location))
    path.parent.mkdir(parents=True, exist_ok=True)
    for stale in path.parent.glob(f"{path.stem}.*.tmp"):
        stale.unlink(missing_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=f"{path.stem}.", suffix=".tmp", delete=False) as draft:
        try:
            draft.write(stored.model_dump_json(indent=1))
            draft.flush()
            os.fsync(draft.fileno())
        except BaseException:
            draft.close()
            Path(draft.name).unlink()
            raise
    os.replace(draft.name, path)


def locked(workspace: Path, location: Path) -> FileLock:
    path = store_path(workspace, location)
    path.parent.mkdir(parents=True, exist_ok=True)
    return FileLock(path.with_suffix(".lock"))


def survey(workspace: Path, location: Path) -> list[Row]:
    root = resolved(location)
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    if root.is_relative_to(resolved(workspace)):
        raise ValueError(f"location {root} is the workspace or inside it; the workspace is never part of a source")
    with locked(workspace, root):
        if store_path(workspace, root).exists():
            raise FileExistsError(f"already surveyed: {root}")
        own = resolved(workspace)
        rows = [Row(entry=entry) for entry in listing(root) if not (root / entry).is_relative_to(own)]
        save(workspace, Stored(location=str(root), rows=rows))
    return rows


def tag(workspace: Path, location: Path, tags: list[Tag]) -> Checked:
    with locked(workspace, location):
        stored = load(workspace, location)
        blank = {row.entry for row in stored.rows if row.reason is None}
        times = Counter(each.entry for each in tags)
        filled = {each.entry: each.reason for each in tags if each.entry in blank and times[each.entry] == 1}
        rows = [row.model_copy(update={"reason": filled.get(row.entry, row.reason)}) for row in stored.rows]
        save(workspace, stored.model_copy(update={"rows": rows}))
    missing = [row.entry for row in rows if row.reason is None]
    return Checked(
        done=not missing,
        missing=missing,
        extra=sorted({each.entry for each in tags} - blank),
        repeated=sorted(entry for entry, count in times.items() if count > 1),
    )
