import os
import subprocess
import tempfile
from collections.abc import Callable
from itertools import takewhile
from pathlib import Path


class GitRefused(RuntimeError):
    def __init__(self, location: Path, code: int, output: str) -> None:
        super().__init__(location, code, output)
        self.location = location
        self.code = code
        self.output = output


class GitMissing(RuntimeError):
    def __init__(self, location: Path) -> None:
        super().__init__(location)
        self.location = location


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
        raise GitMissing(location) from missing


def git(location: Path, *args: str) -> bytes:
    match run_git(location, *args):
        case subprocess.CompletedProcess(returncode=0, stdout=out):
            return out
        case done:
            raise GitRefused(location, done.returncode, done.stderr.decode().strip())


def read_device(folder: Path) -> int:
    return folder.stat().st_dev


def list_folders_on_device(location: Path, get_device: Callable[[Path], int]) -> list[Path]:
    device = get_device(location)
    return list(takewhile(lambda folder: get_device(folder) == device, (location, *location.parents)))


def is_git_directory(location: Path, candidate: Path) -> bool:
    return run_git(location, "rev-parse", "--resolve-git-dir", str(candidate)).returncode == 0


def is_in_repository(location: Path, get_device: Callable[[Path], int]) -> bool:
    return any(
        is_git_directory(location, candidate)
        for folder in list_folders_on_device(location, get_device)
        for candidate in (folder / ".git", folder)
    )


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


def listing(location: Path, get_device: Callable[[Path], int] = read_device) -> list[str]:
    return tracked(location) if is_in_repository(location, get_device) else untracked(location)
