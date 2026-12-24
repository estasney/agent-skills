import errno
import os
import stat
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import Connection, delete, insert, select

from agent_skills_mcp.atlas import git, orm
from agent_skills_mcp.atlas.db import execute_each
from agent_skills_mcp.atlas.disk import find_disk_paths, list_shadowed
from agent_skills_mcp.atlas.records import Closed
from agent_skills_mcp.models.base import expand_home


class NoLocation(FileNotFoundError):
    def __init__(self, location: Path) -> None:
        super().__init__(location)
        self.location = location


class DatabaseLocation(ValueError):
    def __init__(self, location: Path) -> None:
        super().__init__(location)
        self.location = location


class ClosedRules(PermissionError):
    def __init__(self, paths: list[Path]) -> None:
        super().__init__(paths)
        self.paths = paths


class Walked(Closed):
    folders: list[Path]
    closed: list[Path]


class Entries(Closed):
    entries: list[str]
    unopened: list[str]


def resolve_location(location: Path) -> Path:
    path = expand_home(location).resolve()
    return find_disk_paths([path])[path]


def list_database_files(database: Path) -> frozenset[Path]:
    return frozenset(
        {database, *(database.with_name(database.name + suffix) for suffix in ("-wal", "-shm", "-journal"))}
    )


def is_present(path: Path) -> bool:
    try:
        mode = path.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return stat.S_ISREG(mode) or stat.S_ISLNK(mode)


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


def list_repository_parts(marker: Path) -> list[Path]:
    folder = marker
    if stat.S_ISREG(marker.stat().st_mode):
        content = os.fsdecode(marker.read_bytes())
        if not content.startswith("gitdir: "):
            return []
        folder = marker.parent / content.removeprefix("gitdir: ").rstrip("\r\n")
    try:
        shared = folder / os.fsdecode((folder / "commondir").read_bytes()).rstrip("\r\n")
    except FileNotFoundError:
        shared = folder
    return [
        folder / "HEAD",
        shared / "objects" / "HEAD",
        shared / "refs" / "HEAD",
    ]


def is_repository_closed(marker: Path) -> bool:
    try:
        return any(find_closed(part) for part in list_repository_parts(marker))
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False


def list_closed_repositories(folders: Sequence[Path]) -> list[Path]:
    return [
        closed
        for marker in (folder / ".git" for folder in folders)
        if (closed := find_closed(marker) or (marker if is_repository_closed(marker) else None))
    ]


def list_folder_entries(root: Path, own: frozenset[Path]) -> Entries:
    listing = git.find_listing(root)
    ruling = [folder for folder in listing.searched if folder.is_relative_to(listing.top)]
    if above := [*list_closed_repositories(listing.searched), *list_closed_rules(ruling)]:
        raise ClosedRules(above)
    walked = walk_folders(root, listing.repositories | listing.ignored)
    hidden = {*list_closed_repositories(walked.folders), *list_closed_rules(walked.folders)}
    closed = {*walked.closed, *(each if each in walked.folders else each.parent for each in hidden)}
    outer = {folder for folder in closed if closed.isdisjoint(folder.parents)}
    present = {
        entry: path
        for entry in sorted(listing.files)
        if closed.isdisjoint((path := root / entry).parents) and path not in own and is_present(path)
    }
    shadowed = list_shadowed(list(present.values()))
    return Entries(
        entries=[entry for entry, path in present.items() if path not in shadowed],
        unopened=sorted(
            each.relative_to(root).as_posix() for each in outer | {each for each in hidden if each.parent in outer}
        ),
    )


def list_entries(root: Path, database: Path) -> Entries:
    own = list_database_files(find_disk_paths([database])[database])
    match root.is_dir():
        case True:
            return list_folder_entries(root, own)
        case False if root in own:
            raise DatabaseLocation(root)
        case False if root.is_file():
            return Entries(entries=["."], unopened=[])
        case _:
            raise NoLocation(root)


def record_listing(connection: Connection, root: Path, listed: list[str], unopened: list[str]) -> None:
    connection.execute(
        insert(orm.LatestListing).prefix_with("OR REPLACE"),
        {"location": root.as_uri(), "entries": listed},
    )
    connection.execute(delete(orm.Unopened).where(orm.Unopened.location == root.as_uri()))
    execute_each(connection, insert(orm.Unopened), [{"location": root.as_uri(), "path": path} for path in unopened])


def read_latest_listing(connection: Connection, root: Path) -> set[str] | None:
    match connection.scalar(select(orm.LatestListing.entries).where(orm.LatestListing.location == root.as_uri())):
        case None:
            return None
        case found:
            return set(found)


def read_unopened(connection: Connection, root: Path) -> list[str]:
    return list(
        connection.scalars(
            select(orm.Unopened.path).where(orm.Unopened.location == root.as_uri()).order_by(orm.Unopened.path)
        )
    )
