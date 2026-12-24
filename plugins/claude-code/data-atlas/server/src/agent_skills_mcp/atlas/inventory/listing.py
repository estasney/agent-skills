import os
from pathlib import Path

from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.inventory import git
from agent_skills_mcp.atlas.inventory.disk import find_state
from agent_skills_mcp.atlas.models.base import Closed
from agent_skills_mcp.atlas.models.inventory import State


class Entries(Closed):
    files: list[Path]
    unopened: list[Path]
    repositories: frozenset[Path]


def find_closed_folders(root: Path, skipped: frozenset[Path]) -> set[Path]:
    closed: set[Path] = set()

    def keep_closed(error: OSError) -> None:
        match error:
            case FileNotFoundError() | NotADirectoryError():
                pass
            case _:
                closed.add(Path(error.filename))

    if skipped.isdisjoint((root, *root.parents)):
        for name, inside, _ in os.walk(root, onerror=keep_closed):
            inside[:] = [each for each in inside if each != ".git" and Path(name) / each not in skipped]
    return closed


def list_folder_entries(root: Path) -> Entries:
    listing = git.find_listing(root)
    closed = find_closed_folders(root, listing.repositories | listing.ignored)
    return Entries(
        files=[
            path
            for entry in sorted(listing.files)
            if closed.isdisjoint((path := root / entry).parents) and find_state(path) != State.MISSING
        ],
        unopened=[folder for folder in closed if closed.isdisjoint(folder.parents)],
        repositories=listing.repositories,
    )


def list_entries(root: Path) -> Entries:
    match root.is_dir():
        case True:
            return list_folder_entries(root)
        case False if root.is_file():
            return Entries(files=[root], unopened=[], repositories=frozenset())
        case False:
            raise Refusal("location", f"There is no file or folder at {root}", "the path of an existing folder or file")
