import subprocess
import tempfile
from pathlib import Path

from agent_skills_mcp.atlas.models.base import Closed


class Listing(Closed):
    top: Path
    files: frozenset[str]
    repositories: frozenset[Path]
    ignored: frozenset[Path]


def run_git(location: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(location), *args], stdin=subprocess.DEVNULL, capture_output=True, check=False
    )


def read_names(location: Path, *args: str) -> list[str]:
    done = run_git(location, *args)
    done.check_returncode()
    return [name for name in done.stdout.decode().split("\0") if name]


def read_listing(location: Path, top: Path, *options: str) -> Listing:
    others = read_names(location, *options, "ls-files", "-z", "--others", "--exclude-standard")
    tracked = [
        (entry.partition(" ")[0], entry.partition("\t")[2])
        for entry in read_names(location, *options, "ls-files", "-z", "--stage")
    ]
    ignored = read_names(top, *options, "ls-files", "-z", "--others", "--ignored", "--directory", "--exclude-standard")
    return Listing(
        top=top,
        files=frozenset({*(name for name in others if not name.endswith("/")), *(name for _, name in tracked)}),
        repositories=frozenset(
            {
                *(location / name for name in others if name.endswith("/")),
                *(location / name for mode, name in tracked if mode == "160000"),
            }
        ),
        ignored=frozenset(top / name for name in ignored),
    )


def read_folder_listing(location: Path) -> Listing:
    with tempfile.TemporaryDirectory() as scratch:
        run_git(Path(scratch), "init", "-q", "--bare", ".").check_returncode()
        return read_listing(location, location, f"--git-dir={scratch}", f"--work-tree={location}")


def find_listing(location: Path) -> Listing:
    match run_git(location, "rev-parse", "--show-toplevel"):
        case subprocess.CompletedProcess(returncode=0, stdout=top):
            return read_listing(location, Path(top.decode().removesuffix("\n")))
        case _:
            return read_folder_listing(location)
