import hashlib
from enum import StrEnum
from pathlib import Path
from typing import Annotated
from urllib.parse import unquote_to_bytes

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from data_atlas.inventory import content, is_text, resolved, source_of, text_table
from data_atlas.store import EntityId, Start, Store, StringValue, store_path

Version = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Fragments = Annotated[list[str], Field(min_length=1)]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Status(StrEnum):
    PENDING = "pending"
    LINKED = "linked"
    DROPPED = "dropped"


class Directive(Closed):
    prefix: str | None
    start: str
    end: str | None
    suffix: str | None


class Position(Closed):
    start: int
    end: int


class Text(Closed):
    text: str
    version: Version


class State(StrEnum):
    READY = "ready"
    CHANGED = "changed"
    MISSING = "missing"
    NOT_REGULAR = "not regular"
    NOT_JUDGED = "not judged"


class Pending(Closed):
    path: str
    size: int | None
    status: State


class Done(Closed):
    done: bool


class Marked(Closed):
    stored: int
    already: int


class Mention(Closed):
    file: EntityId
    version: Version
    start: int
    end: int
    quote: str
    status: Status


class NotListed(LookupError):
    pass


class NotText(ValueError):
    pass


class StaleVersion(ValueError):
    pass


class FileChanged(ValueError):
    pass


class FileMissing(LookupError):
    pass


class NotJudged(ValueError):
    pass


class BadFragment(ValueError):
    pass


class Unmatched(ValueError):
    pass


class Refused(ValueError):
    def __init__(self, failures: dict[str, BadFragment | Unmatched]) -> None:
        self.failures = failures
        super().__init__("; ".join(f"{fragment!r}: {why}" for fragment, why in failures.items()))


def tables() -> list[str]:
    return [
        "CREATE TABLE IF NOT EXISTS staged ("
        "file TEXT NOT NULL, version TEXT NOT NULL, start INTEGER NOT NULL, stop INTEGER NOT NULL, "
        "quote TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('pending', 'linked', 'dropped')), "
        "PRIMARY KEY (file, version, start, stop)) STRICT",
        "CREATE TABLE IF NOT EXISTS annotated (file TEXT NOT NULL, version TEXT NOT NULL, "
        "PRIMARY KEY (file, version)) STRICT",
    ]


def prepared(store: Store) -> None:
    for table in [*tables(), text_table()]:
        store.connection.execute(table)


def must_encode() -> frozenset[str]:
    return frozenset('"<>`&')


def term(raw: str) -> str:
    if not raw:
        raise BadFragment("a term is empty")
    if "-" in raw:
        raise BadFragment(f"term {raw!r} has an unencoded '-'")
    try:
        return unquote_to_bytes(raw).decode("utf-8")
    except UnicodeDecodeError as wrong:
        raise BadFragment(f"term {raw!r} does not percent-decode to UTF-8") from wrong


def directive(fragment: str) -> Directive:
    if not fragment.startswith("text="):
        raise BadFragment("it does not start with 'text='")
    value = fragment.removeprefix("text=")
    unencoded = sorted({each for each in value if not "\x20" < each < "\x7f" or each in must_encode()})
    if unencoded:
        raise BadFragment(f"these characters must be percent-encoded: {unencoded}")
    tokens = value.split(",")
    if len(tokens) > 4:
        raise BadFragment("it has more than four terms")
    prefix = suffix = None
    if tokens[0].endswith("-"):
        prefix = term(tokens.pop(0)[:-1])
    if not tokens:
        raise BadFragment("it has no start term")
    if tokens[-1].startswith("-"):
        suffix = term(tokens.pop()[1:])
    match tokens:
        case [start]:
            return Directive(prefix=prefix, start=term(start), end=None, suffix=suffix)
        case [start, end]:
            return Directive(prefix=prefix, start=term(start), end=term(end), suffix=suffix)
        case []:
            raise BadFragment("it has no start term")
        case _:
            raise BadFragment("it has more than two terms between prefix and suffix")


def occurrences(text: str, found: str) -> list[int]:
    at = text.find(found)
    seen: list[int] = []
    while at >= 0:
        seen.append(at)
        at = text.find(found, at + 1)
    return seen


def matches(text: str, wanted: Directive) -> list[Position]:
    found: list[Position] = []
    for start in occurrences(text, wanted.start):
        if wanted.prefix is not None and not text.endswith(wanted.prefix, 0, start):
            continue
        stop = start + len(wanted.start)
        if wanted.end is not None:
            after = text.find(wanted.end, stop)
            if after < 0:
                continue
            stop = after + len(wanted.end)
        if wanted.suffix is not None and not text.startswith(wanted.suffix, stop):
            continue
        found.append(Position(start=start, end=stop))
    return found


def position(text: str, fragment: str) -> Position:
    match matches(text, directive(fragment)):
        case [one]:
            return one
        case []:
            raise Unmatched("it matches no text")
        case many:
            raise Unmatched(f"it matches {len(many)} places")


def existing(workspace: Path) -> Store:
    path = store_path(workspace)
    if not path.is_file():
        raise FileNotFoundError(f"no store in workspace {workspace}")
    return Store(path)


def hash_of(store: Store, entity: EntityId) -> str:
    match [
        each.value.value
        for each in store.statements(entity)
        if each.property == Start.CONTENT_HASH and isinstance(each.value, StringValue)
    ]:
        case [found]:
            return found
        case found:
            raise LookupError(f"{entity} has {len(found)} content hashes")


def listed(store: Store, location: Path) -> tuple[Path, list[tuple[EntityId, str]]]:
    root = resolved(location)
    source = source_of(store, root)
    if source is None:
        raise FileNotFoundError(f"not surveyed: {root}")
    return root, [(entity, entry) for entity, entry, _ in store.files(source)]


def entity_at(root: Path, found: list[tuple[EntityId, str]], path: str) -> EntityId:
    match [entity for entity, entry in found if entry == path]:
        case [entity]:
            return entity
        case _:
            raise NotListed(f"{path} is not a file in the listing of {root}")


def regular(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def pending(entry: str, on_disk: Path, version: str) -> Pending:
    if not on_disk.exists() and not on_disk.is_symlink():
        return Pending(path=entry, size=None, status=State.MISSING)
    if not regular(on_disk):
        return Pending(path=entry, size=None, status=State.NOT_REGULAR)
    data = on_disk.read_bytes()
    match hashlib.sha256(data).hexdigest() == version:
        case True:
            return Pending(path=entry, size=len(data), status=State.READY)
        case False:
            return Pending(path=entry, size=len(data), status=State.CHANGED)


def recorded(store: Store) -> set[tuple[EntityId, str]]:
    return {(file, version) for file, version in store.connection.execute("SELECT file, version FROM annotated")}


def judged(store: Store, entity: EntityId, version: str, on_disk: Path) -> bool | None:
    match store.connection.execute(
        "SELECT text FROM listed_text WHERE file = ? AND version = ?", (entity, version)
    ).fetchall():
        case [(found,)]:
            return bool(found)
        case _:
            pass
    if not on_disk.is_symlink() and not on_disk.is_file():
        return None
    data = content(on_disk)
    if hashlib.sha256(data).hexdigest() != version:
        return None
    text = is_text(on_disk, data)
    store.connection.execute("INSERT OR IGNORE INTO listed_text VALUES (?, ?, ?)", (entity, version, int(text)))
    return text


def size_of(on_disk: Path) -> int | None:
    return on_disk.stat().st_size if regular(on_disk) else None


def files(workspace: Path, location: Path) -> list[Pending]:
    store = existing(workspace)
    try:
        with store.transaction():
            prepared(store)
            root, found = listed(store, location)
            finished = recorded(store)
            left = [
                (entry, version, judged(store, entity, version, root / entry))
                for entity, entry in found
                for version in [hash_of(store, entity)]
                if (entity, version) not in finished
            ]
    finally:
        store.close()
    return [
        Pending(path=entry, size=size_of(root / entry), status=State.NOT_JUDGED)
        if text is None
        else pending(entry, root / entry, version)
        for entry, version, text in left
        if text is not False
    ]


def opened_file(store: Store, location: Path, path: str) -> tuple[EntityId, str, str]:
    root, found = listed(store, location)
    entity = entity_at(root, found, path)
    on_disk = root / path
    if not on_disk.exists() and not on_disk.is_symlink():
        raise FileMissing(f"no file at {path}; it was removed since listing")
    if not regular(on_disk):
        raise NotText(f"{path} is not a regular file")
    version = hash_of(store, entity)
    match judged(store, entity, version, on_disk):
        case None:
            raise NotJudged(f"{path} was listed before text files were recorded and has changed since; not judged")
        case False:
            raise NotText(f"{path} was not a UTF-8 text file when it was listed")
        case True:
            pass
    data = on_disk.read_bytes()
    if hashlib.sha256(data).hexdigest() != version:
        raise FileChanged(f"{path} changed since listing")
    return entity, version, data.decode("utf-8")


def read(workspace: Path, location: Path, path: str) -> Text:
    store = existing(workspace)
    try:
        with store.transaction():
            prepared(store)
        _, version, text = opened_file(store, location, path)
    finally:
        store.close()
    return Text(text=text, version=version)


def mark(workspace: Path, location: Path, path: str, version: str, fragments: list[str]) -> Marked:
    store = existing(workspace)
    try:
        with store.transaction():
            prepared(store)
            file, recorded, text = opened_file(store, location, path)
            if recorded != version:
                raise StaleVersion(f"version {version} of {path} is not the version in the store, {recorded}")
            failed: dict[str, BadFragment | Unmatched] = {}
            found: dict[Position, None] = {}
            for fragment in fragments:
                try:
                    found[position(text, fragment)] = None
                except (BadFragment, Unmatched) as why:
                    failed[fragment] = why
            if failed:
                raise Refused(failed)
            stored = sum(
                store.connection.execute(
                    "INSERT OR IGNORE INTO staged VALUES (?, ?, ?, ?, ?, ?)",
                    (file, version, each.start, each.end, text[each.start : each.end], Status.PENDING.value),
                ).rowcount
                for each in found
            )
    finally:
        store.close()
    return Marked(stored=stored, already=len(found) - stored)


def done(workspace: Path, location: Path, path: str, version: str) -> Done:
    store = existing(workspace)
    try:
        with store.transaction():
            prepared(store)
            root, found = listed(store, location)
            file = entity_at(root, found, path)
            recorded = hash_of(store, file)
            if recorded != version:
                raise StaleVersion(f"version {version} of {path} is not the version in the store, {recorded}")
            store.connection.execute("INSERT OR IGNORE INTO annotated VALUES (?, ?)", (file, version))
    finally:
        store.close()
    return Done(done=True)


def staged(workspace: Path) -> list[Mention]:
    store = existing(workspace)
    try:
        with store.transaction():
            prepared(store)
        found = store.connection.execute(
            "SELECT file, version, start, stop, quote, status FROM staged ORDER BY file, version, start, stop"
        ).fetchall()
    finally:
        store.close()
    return [
        Mention(file=file, version=version, start=start, end=stop, quote=quote, status=Status(status))
        for file, version, start, stop, quote, status in found
    ]
