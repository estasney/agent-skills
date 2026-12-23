import hashlib
import json
import os
import subprocess
import tempfile
from collections import Counter
from enum import StrEnum
from pathlib import Path, PurePosixPath

from pydantic import BaseModel, ConfigDict, TypeAdapter

from data_atlas.settings import DatabaseSettings
from data_atlas.store import (
    Claim,
    Create,
    Edits,
    EntityId,
    EntityValue,
    Start,
    Statement,
    Store,
    StringValue,
    Terms,
    Update,
    inventory_terms,
    opened,
    rows,
    server_agent,
    text,
    worker_agent,
)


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


class GitRefused(RuntimeError):
    pass


class NoLocation(FileNotFoundError):
    pass


class DatabaseLocation(ValueError):
    pass


class NotSurveyed(FileNotFoundError):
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


def content(path: Path) -> bytes:
    match path.is_symlink():
        case True:
            return os.fsencode(os.readlink(path))
        case False:
            return path.read_bytes()


def content_hash(path: Path) -> str:
    return hashlib.sha256(content(path)).hexdigest()


def text_table() -> str:
    return (
        "CREATE TABLE IF NOT EXISTS listed_text (file TEXT NOT NULL, version TEXT NOT NULL, "
        "text INTEGER NOT NULL CHECK (text IN (0, 1)), PRIMARY KEY (file, version)) STRICT"
    )


def decodes(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def is_text(path: Path, data: bytes) -> bool:
    return not path.is_symlink() and decodes(data)


def record_text(store: Store, root: Path, files: list[tuple[EntityId, str, bytes]]) -> None:
    store.connection.execute(text_table())
    store.connection.executemany(
        "INSERT OR REPLACE INTO listed_text VALUES (?, ?, ?)",
        [(entity, hashlib.sha256(data).hexdigest(), int(is_text(root / entry, data))) for entity, entry, data in files],
    )


def listing_table() -> str:
    return "CREATE TABLE IF NOT EXISTS latest_listing (location TEXT PRIMARY KEY, entries TEXT NOT NULL) STRICT"


def record_listing(store: Store, root: Path, listed: list[str]) -> None:
    store.connection.execute(listing_table())
    store.connection.execute(
        "INSERT OR REPLACE INTO latest_listing VALUES (?, ?)", (root.as_uri(), json.dumps(listed, ensure_ascii=False))
    )


def latest_listing(store: Store, root: Path) -> set[str] | None:
    store.connection.execute(listing_table())
    match rows(store.connection, "SELECT entries FROM latest_listing WHERE location = ?", root.as_uri()):
        case [(found,)]:
            return set(TypeAdapter(list[str]).validate_json(text(found)))
        case _:
            return None


def source_of(store: Store, root: Path) -> EntityId | None:
    found = [
        entity
        for entity in store.with_value(Start.LOCATION, StringValue(value=root.as_uri()))
        if not store.removed(entity)
    ]
    return found[0] if found else None


def claim(prop: Start, value: EntityValue | StringValue, reference: str) -> Claim:
    return Claim(property=prop.value, value=value, references=frozenset({reference}))


def kind(start: Start) -> EntityValue:
    return EntityValue(id=start.value)


def database_files(database: Path) -> frozenset[Path]:
    return frozenset(
        {database, *(database.with_name(database.name + suffix) for suffix in ("-wal", "-shm", "-journal"))}
    )


def entries(root: Path, database: Path) -> list[str]:
    own = database_files(database)
    match root.is_dir():
        case True:
            return [entry for entry in listing(root) if root / entry not in own]
        case False if root in own:
            raise DatabaseLocation(f"location {root} is the database; the database is never part of a source")
        case False if root.is_file():
            return ["."]
        case _:
            raise NoLocation(str(root))


def directories(listed: list[str]) -> list[PurePosixPath]:
    return sorted(
        {parent for entry in listed for parent in PurePosixPath(entry).parents if parent != PurePosixPath(".")},
        key=lambda each: (len(each.parts), each),
    )


def untagged(store: Store, source: EntityId) -> set[str]:
    return {entry for _, entry, reason in store.files(source) if reason is None}


def survey(settings: DatabaseSettings, location: Path) -> list[Row]:
    root = resolved(location)
    own = settings.database
    if not own.exists():
        entries(root, own)
    store = opened(settings)
    try:
        with store.transaction():
            listed = entries(root, own)
            run = store.reference(server_agent(), root.as_uri())
            blank = untagged(store, write(store, root, listed, run))
            record_listing(store, root, listed)
    finally:
        store.close()
    return [Row(entry=entry) for entry in listed if entry in blank]


def write(store: Store, root: Path, listed: list[str], run: str) -> EntityId:
    located = claim(Start.LOCATION, StringValue(value=root.as_uri()), run)
    read = {entry: content(root / entry) for entry in listed}
    if listed == ["."]:
        file = placed(
            store, root, ".", Start.FILE, [*described(entry_claims(".", run, Start.FILE), read["."], run)], [located]
        )
        record_text(store, root, [(file, ".", read["."])])
        return file
    source = placed(
        store, root, ".", Start.DIRECTORY, [claim(Start.INSTANCE_OF, kind(Start.DIRECTORY), run)], [located]
    )
    made: dict[PurePosixPath, EntityId] = {PurePosixPath("."): source}
    for folder in directories(listed):
        made[folder] = placed(
            store,
            root,
            str(folder),
            Start.DIRECTORY,
            entry_claims(str(folder), run, Start.DIRECTORY),
            [part_of(made[folder.parent], run)],
        )
    record_text(
        store,
        root,
        [
            (
                placed(
                    store,
                    root,
                    entry,
                    Start.FILE,
                    described(entry_claims(entry, run, Start.FILE), read[entry], run),
                    [part_of(made[PurePosixPath(entry).parent], run)],
                ),
                entry,
                read[entry],
            )
            for entry in listed
        ],
    )
    return source


def placed(store: Store, root: Path, entry: str, start: Start, made: list[Claim], always: list[Claim]) -> EntityId:
    match store.inventoried_at(str(root / entry)):
        case None:
            terms = inventory_terms(root / entry, start)
            [entity] = store.apply(
                server_agent(),
                [
                    Create(
                        label=terms["label"],
                        description=terms["description"],
                        aliases=terms["add_aliases"],
                        claims=[*made, *always],
                    )
                ],
            )
            return entity
        case found:
            store.apply(server_agent(), seen_again(store, found, root / entry, start, made, always))
            return found


def seen_again(
    store: Store, entity: EntityId, path: Path, start: Start, made: list[Claim], always: list[Claim]
) -> list[Edits]:
    if store.kind(entity) == start:
        return [Update(entity=entity, add=always), *reread(store, entity, made)]
    return [
        Update(
            entity=entity,
            add=[*made, *always],
            remove=[each.id for each in store.statements(entity) if of_kind(each)],
        ),
        Terms(entity=entity, description=inventory_terms(path, start)["description"]),
    ]


def of_kind(statement: Statement) -> bool:
    match statement:
        case Statement(property=Start.INSTANCE_OF, value=EntityValue(id=Start.FILE | Start.DIRECTORY)):
            return True
        case Statement(property=Start.CONTENT_HASH):
            return True
        case _:
            return False


def reread(store: Store, entity: EntityId, made: list[Claim]) -> list[Update]:
    new = [each for each in made if each.property == Start.CONTENT_HASH]
    held = [each for each in store.statements(entity) if each.property == Start.CONTENT_HASH]
    if [each.value for each in held] == [each.value for each in new]:
        return []
    return [Update(entity=entity, add=new, remove=[each.id for each in held])]


def part_of(parent: EntityId, run: str) -> Claim:
    return claim(Start.PART_OF, EntityValue(id=parent), run)


def entry_claims(entry: str, run: str, start: Start) -> list[Claim]:
    return [claim(Start.INSTANCE_OF, kind(start), run), claim(Start.PATH, StringValue(value=entry), run)]


def described(claims: list[Claim], data: bytes, run: str) -> list[Claim]:
    return [*claims, claim(Start.CONTENT_HASH, StringValue(value=hashlib.sha256(data).hexdigest()), run)]


def tag(settings: DatabaseSettings, location: Path, tags: list[Tag]) -> Checked:
    root = resolved(location)
    model = worker_agent()
    store = opened(settings)
    try:
        with store.transaction():
            source = source_of(store, root)
            if source is None:
                raise NotSurveyed(f"not surveyed: {root}")
            listed = {entry: entity for entity, entry, _ in store.files(source)}
            blank = untagged(store, source)
            times = Counter(each.entry for each in tags)
            filled = [each for each in tags if each.entry in blank and times[each.entry] == 1]
            store.apply(
                model,
                [
                    Update(
                        entity=listed[each.entry],
                        add=[
                            claim(
                                Start.INVENTORY_REASON,
                                StringValue(value=each.reason.value),
                                store.reference(model, (root / each.entry).as_uri()),
                            )
                        ],
                    )
                    for each in filled
                ],
            )
            left = blank - {each.entry for each in filled}
            latest = latest_listing(store, root)
            missing = sorted(left if latest is None else left & latest)
    finally:
        store.close()
    return Checked(
        done=not missing,
        missing=missing,
        extra=sorted({each.entry for each in tags} - blank),
        repeated=sorted(entry for entry, count in times.items() if count > 1),
    )


def inventory(settings: DatabaseSettings, location: Path) -> list[Row]:
    root = resolved(location)
    store = opened(settings)
    try:
        source = source_of(store, root)
        if source is None:
            raise NotSurveyed(f"not surveyed: {root}")
        return [
            Row(entry=entry, reason=None if reason is None else Reason(reason))
            for _, entry, reason in store.files(source)
        ]
    finally:
        store.close()
