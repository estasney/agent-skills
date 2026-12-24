import errno
import os
import stat
from collections.abc import Sequence
from pathlib import Path

from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.inventory import git
from agent_skills_mcp.atlas.inventory.disk import find_state
from agent_skills_mcp.atlas.models.base import Closed
from agent_skills_mcp.atlas.models.inventory import State


class Walked(Closed):
    folders: list[Path]
    closed: list[Path]


class Entries(Closed):
    files: list[Path]
    unopened: list[Path]
    repositories: frozenset[Path]


def list_database_files(database: Path) -> frozenset[Path]:
    return frozenset(
        {database, *(database.with_name(database.name + suffix) for suffix in ("-wal", "-shm", "-journal"))}
    )


def walk_folders(root: Path, skipped: frozenset[Path]) -> Walked:
    folders: list[Path] = []
    closed: list[Path] = []

    def keep_closed(error: OSError) -> None:
        match error:
            case FileNotFoundError() | NotADirectoryError():
                pass
            case _:
                closed.append(Path(error.filename))

    if skipped.isdisjoint((root, *root.parents)):
        for name, inside, _ in os.walk(root, onerror=keep_closed):
            folder = Path(name)
            folders.append(folder)
            inside[:] = [each for each in inside if each != ".git" and folder / each not in skipped]
    return Walked(folders=folders, closed=closed)


def find_closed(path: Path) -> Path | None:
    try:
        mode = path.lstat().st_mode
    except OSError as refused:
        absent = {errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.ENAMETOOLONG}
        return None if refused.errno in absent else path.parent
    if not stat.S_ISREG(mode):
        return None
    try:
        path.open("rb").close()
    except FileNotFoundError:
        return None
    except OSError:
        return path
    return None


def list_closed_rules(folders: Sequence[Path]) -> list[Path]:
    return [closed for folder in folders if (closed := find_closed(folder / ".gitignore"))]


def list_folder_entries(root: Path, own: frozenset[Path]) -> Entries:
    listing = git.find_listing(root)
    ruling = [folder for folder in listing.searched if folder.is_relative_to(listing.top)]
    if above := list_closed_rules(ruling):
        raise Refusal(
            "location",
            f"This server cannot open {' and '.join(map(str, above))}, so it cannot tell what git ignores",
            "it again after this server can open them",
        )
    walked = walk_folders(root, listing.repositories | listing.ignored)
    hidden = set(list_closed_rules(walked.folders))
    closed = {*walked.closed, *(each if each in walked.folders else each.parent for each in hidden)}
    outer = {folder for folder in closed if closed.isdisjoint(folder.parents)}
    return Entries(
        files=[
            path
            for entry in sorted(listing.files)
            if closed.isdisjoint((path := root / entry).parents)
            and path not in own
            and find_state(path) != State.MISSING
        ],
        unopened=[*outer, *(each for each in hidden if each.parent in outer)],
        repositories=listing.repositories,
    )


def list_entries(root: Path, database: Path) -> Entries:
    own = list_database_files(database)
    match root.is_dir():
        case True:
            return list_folder_entries(root, own)
        case False if root in own:
            raise Refusal(
                "location",
                f"{root} is the database. The database is never part of a source",
                "a folder or file other than the database",
            )
        case False if root.is_file():
            return Entries(files=[root], unopened=[], repositories=frozenset())
        case _:
            raise Refusal("location", f"There is no file or folder at {root}", "the path of an existing folder or file")
