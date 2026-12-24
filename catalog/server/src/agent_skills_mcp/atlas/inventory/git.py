import os
import subprocess
import tempfile
from itertools import takewhile
from pathlib import Path

from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.models.base import Closed


class Listing(Closed):
    top: Path
    searched: list[Path]
    files: frozenset[str]
    repositories: frozenset[Path]
    ignored: frozenset[Path]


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
            stdin=subprocess.DEVNULL,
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
        raise Refusal(
            "location", f"git is not installed, so {location} cannot be listed", "a folder that git can read"
        ) from missing


def read_git_output(location: Path, *args: str) -> bytes:
    match run_git(location, *args):
        case subprocess.CompletedProcess(returncode=0, stdout=out):
            return out
        case done:
            raise Refusal(
                "location",
                f"git ended with exit code {done.returncode} for {location} and wrote {done.stderr.decode().strip()}",
                "a folder that git can read",
            )


def list_folders_on_device(location: Path) -> list[Path]:
    device = location.stat().st_dev
    return list(takewhile(lambda folder: folder.stat().st_dev == device, (location, *location.parents)))


def is_git_directory(location: Path, candidate: Path) -> bool:
    return run_git(location, "rev-parse", "--resolve-git-dir", str(candidate)).returncode == 0


def is_in_repository(location: Path) -> bool:
    return any(
        is_git_directory(location, candidate)
        for folder in list_folders_on_device(location)
        for candidate in (folder / ".git", folder)
    )


def read_names(location: Path, *args: str) -> list[str]:
    return [name for name in read_git_output(location, *args).decode().split("\0") if name]


def find_top(location: Path) -> Path:
    return Path(read_git_output(location, "rev-parse", "--show-toplevel").decode().removesuffix("\n"))


def read_listing(location: Path, top: Path, searched: list[Path], *options: str) -> Listing:
    rules = "--exclude-per-directory=.gitignore"
    others = read_names(location, *options, "ls-files", "-z", "--others", rules)
    tracked = [
        (entry.partition(" ")[0], entry.partition("\t")[2])
        for entry in read_names(location, *options, "ls-files", "-z", "--stage")
    ]
    ignored = read_names(top, *options, "ls-files", "-z", "--others", "--ignored", "--directory", rules)
    return Listing(
        top=top,
        searched=searched,
        files=frozenset({*(name for name in others if not name.endswith("/")), *(name for _, name in tracked)}),
        repositories=frozenset(
            {
                *(location / name for name in others if name.endswith("/")),
                *(location / name for mode, name in tracked if mode == "160000"),
            }
        ),
        ignored=frozenset(top / name for name in ignored),
    )


def read_repository_listing(location: Path) -> Listing:
    top = find_top(location)
    return read_listing(
        location, top, [folder for folder in (location, *location.parents) if folder.is_relative_to(top)]
    )


def read_folder_listing(location: Path, searched: list[Path]) -> Listing:
    with tempfile.TemporaryDirectory() as scratch:
        read_git_output(Path(scratch), "init", "-q", "--bare", ".")
        return read_listing(location, location, searched, f"--git-dir={scratch}", f"--work-tree={location}")


def find_listing(location: Path) -> Listing:
    if is_in_repository(location):
        return read_repository_listing(location)
    return read_folder_listing(location, list_folders_on_device(location))
