import hashlib
import os
import subprocess
import tempfile
from collections import Counter
from enum import StrEnum
from pathlib import Path, PurePosixPath

from pydantic import BaseModel, ConfigDict

from data_atlas.store import (
    Agent,
    Claim,
    Create,
    EntityId,
    EntityValue,
    Start,
    Store,
    StringValue,
    Update,
    opened,
    server_agent,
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


class Listed(Closed):
    source: EntityId
    entries: list[Row]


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


def body_table() -> str:
    return "CREATE TABLE IF NOT EXISTS text (version TEXT PRIMARY KEY, body TEXT NOT NULL) STRICT"


def record_text(store: Store, root: Path, files: list[tuple[EntityId, str, bytes]]) -> None:
    store.connection.execute(text_table())
    store.connection.execute(body_table())
    judged = [
        (entity, hashlib.sha256(data).hexdigest(), is_text(root / entry, data), data) for entity, entry, data in files
    ]
    store.connection.executemany(
        "INSERT OR IGNORE INTO listed_text VALUES (?, ?, ?)",
        [(entity, version, int(text)) for entity, version, text, _ in judged],
    )
    store.connection.executemany(
        "INSERT OR IGNORE INTO text VALUES (?, ?)",
        [(version, data.decode("utf-8")) for _, version, text, data in judged if text],
    )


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


def own_files(database: Path) -> set[Path]:
    return {database.with_name(database.name + suffix) for suffix in ("", "-wal", "-shm", "-journal")}


def entries(root: Path, database: Path) -> list[str]:
    match root.is_dir():
        case True:
            own = own_files(database)
            return [entry for entry in listing(root) if (root / entry).resolve() not in own]
        case False if root.is_file():
            return ["."]
        case _:
            raise FileNotFoundError(str(root))


def directories(listed: list[str]) -> list[PurePosixPath]:
    return sorted(
        {parent for entry in listed for parent in PurePosixPath(entry).parents if parent != PurePosixPath(".")},
        key=lambda each: (len(each.parts), each),
    )


def survey(database: Path, location: Path) -> Listed:
    root = resolved(location)
    listed = entries(root, resolved(database))
    store = opened(database)
    try:
        with store.transaction():
            run = store.reference(server_agent(), root.as_uri())
            found = source_of(store, root)
            source = write(store, root, listed, run) if found is None else rewrite(store, root, found, listed, run)
    finally:
        store.close()
    return Listed(source=source, entries=[Row(entry=entry) for entry in listed])


def write(store: Store, root: Path, listed: list[str], run: str) -> EntityId:
    located = claim(Start.LOCATION, StringValue(value=root.as_uri()), run)
    read = {entry: content(root / entry) for entry in listed}
    if listed == ["."]:
        [file] = store.apply(
            server_agent(), [Create(claims=[*described(entry_claims(".", run, Start.FILE), read["."], run), located])]
        )
        record_text(store, root, [(file, ".", read["."])])
        return file
    [source] = store.apply(
        server_agent(), [Create(claims=[claim(Start.INSTANCE_OF, kind(Start.DIRECTORY), run), located])]
    )
    made: dict[PurePosixPath, EntityId] = {PurePosixPath("."): source}
    for folder in directories(listed):
        [made[folder]] = store.apply(
            server_agent(),
            [Create(claims=[*entry_claims(str(folder), run, Start.DIRECTORY), part_of(made[folder.parent], run)])],
        )
    entities = store.apply(
        server_agent(),
        [
            Create(
                claims=[
                    *described(entry_claims(entry, run, Start.FILE), read[entry], run),
                    part_of(made[PurePosixPath(entry).parent], run),
                ]
            )
            for entry in listed
        ],
    )
    record_text(store, root, [(entity, entry, read[entry]) for entity, entry in zip(entities, listed, strict=True)])
    return source


def hash_statement(store: Store, entity: str) -> tuple[str, str] | None:
    for each in store.statements(entity):
        match each.value:
            case StringValue(value=value) if each.property == Start.CONTENT_HASH:
                return each.id, value
            case _:
                pass
    return None


def folders(store: Store, source: EntityId) -> dict[PurePosixPath, EntityId]:
    found: dict[PurePosixPath, EntityId] = {PurePosixPath("."): source}
    for entity in store.inside(source):
        statements = store.statements(entity)
        if any(each.property == Start.INSTANCE_OF and each.value == kind(Start.DIRECTORY) for each in statements):
            for each in statements:
                match each.value:
                    case StringValue(value=value) if each.property == Start.PATH:
                        found[PurePosixPath(value)] = entity
                    case _:
                        pass
    return found


def rewrite(store: Store, root: Path, source: EntityId, listed: list[str], run: str) -> EntityId:
    known = {path: entity for entity, path, _ in store.files(source)}
    if listed == ["."]:
        known = {".": source}
    made = folders(store, source)
    changed: list[tuple[EntityId, str, bytes]] = []
    for entry in listed:
        data = content(root / entry)
        version = hashlib.sha256(data).hexdigest()
        match known.get(entry):
            case str() as entity:
                current = hash_statement(store, entity)
                if current is not None and current[1] == version:
                    continue
                store.apply(
                    server_agent(),
                    [
                        Update(
                            entity=entity,
                            remove=[] if current is None else [current[0]],
                            add=[claim(Start.CONTENT_HASH, StringValue(value=version), run)],
                        )
                    ],
                )
            case None:
                for folder in reversed(PurePosixPath(entry).parents):
                    if folder not in made:
                        [made[folder]] = store.apply(
                            server_agent(),
                            [
                                Create(
                                    claims=[
                                        *entry_claims(str(folder), run, Start.DIRECTORY),
                                        part_of(made[folder.parent], run),
                                    ]
                                )
                            ],
                        )
                [entity] = store.apply(
                    server_agent(),
                    [
                        Create(
                            claims=[
                                *described(entry_claims(entry, run, Start.FILE), data, run),
                                part_of(made[PurePosixPath(entry).parent], run),
                            ]
                        )
                    ],
                )
        changed.append((entity, entry, data))
    gone = [entity for path, entity in known.items() if path not in listed]
    store.apply(
        server_agent(),
        [
            Update(entity=entity, remove=[current[0]])
            for entity in gone
            if (current := hash_statement(store, entity)) is not None
        ],
    )
    record_text(store, root, changed)
    return source


def part_of(parent: EntityId, run: str) -> Claim:
    return claim(Start.PART_OF, EntityValue(id=parent), run)


def entry_claims(entry: str, run: str, start: Start) -> list[Claim]:
    return [claim(Start.INSTANCE_OF, kind(start), run), claim(Start.PATH, StringValue(value=entry), run)]


def described(claims: list[Claim], data: bytes, run: str) -> list[Claim]:
    return [*claims, claim(Start.CONTENT_HASH, StringValue(value=hashlib.sha256(data).hexdigest()), run)]


def tag(database: Path, location: Path, tags: list[Tag]) -> Checked:
    root = resolved(location)
    model = Agent(kind="SoftwareAgent", name="model")
    store = opened(database)
    try:
        with store.transaction():
            source = source_of(store, root)
            if source is None:
                raise FileNotFoundError(f"not surveyed: {root}")
            found = store.files(source)
            listed = {entry: entity for entity, entry, _ in found}
            blank = {entry for _, entry, reason in found if reason is None}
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
            missing = sorted(blank - {each.entry for each in filled})
    finally:
        store.close()
    return Checked(
        done=not missing,
        missing=missing,
        extra=sorted({each.entry for each in tags} - blank),
        repeated=sorted(entry for entry, count in times.items() if count > 1),
    )


def inventory(database: Path, location: Path) -> list[Row]:
    root = resolved(location)
    store = opened(database)
    try:
        source = source_of(store, root)
        if source is None:
            raise FileNotFoundError(f"not surveyed: {root}")
        return [
            Row(entry=entry, reason=None if reason is None else Reason(reason))
            for _, entry, reason in store.files(source)
        ]
    finally:
        store.close()
