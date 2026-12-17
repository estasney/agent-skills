import hashlib
from enum import StrEnum
from pathlib import Path
from typing import Annotated
from urllib.parse import unquote_to_bytes

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from data_atlas.inventory import resolved, source_of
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


class BadFragment(ValueError):
    pass


class Unmatched(ValueError):
    pass


class Refused(ValueError):
    def __init__(self, failures: dict[str, BadFragment | Unmatched]) -> None:
        self.failures = failures
        super().__init__("; ".join(f"{fragment!r}: {why}" for fragment, why in failures.items()))


def staging() -> str:
    return (
        "CREATE TABLE IF NOT EXISTS staged ("
        "file TEXT NOT NULL, version TEXT NOT NULL, start INTEGER NOT NULL, stop INTEGER NOT NULL, "
        "quote TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('pending', 'linked', 'dropped')), "
        "PRIMARY KEY (file, version, start, stop)) STRICT"
    )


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


def regular(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def utf8(data: bytes) -> bool:
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def files(workspace: Path, location: Path) -> list[str]:
    store = existing(workspace)
    try:
        root, found = listed(store, location)
    finally:
        store.close()
    return [entry for _, entry in found if regular(root / entry) and utf8((root / entry).read_bytes())]


def opened_file(store: Store, location: Path, path: str) -> tuple[EntityId, str, str]:
    root, found = listed(store, location)
    match [entity for entity, entry in found if entry == path]:
        case [entity]:
            pass
        case _:
            raise NotListed(f"{path} is not a file in the listing of {root}")
    on_disk = root / path
    if not regular(on_disk):
        raise NotText(f"{path} is not a regular file")
    data = on_disk.read_bytes()
    version = hash_of(store, entity)
    if hashlib.sha256(data).hexdigest() != version:
        raise FileChanged(f"{path} changed since listing")
    try:
        return entity, version, data.decode("utf-8")
    except UnicodeDecodeError as wrong:
        raise NotText(f"{path} is not UTF-8 text") from wrong


def read(workspace: Path, location: Path, path: str) -> Text:
    store = existing(workspace)
    try:
        _, version, text = opened_file(store, location, path)
    finally:
        store.close()
    return Text(text=text, version=version)


def mark(workspace: Path, location: Path, path: str, version: str, fragments: list[str]) -> Marked:
    store = existing(workspace)
    try:
        with store.transaction():
            store.connection.execute(staging())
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


def staged(workspace: Path) -> list[Mention]:
    store = existing(workspace)
    try:
        with store.transaction():
            store.connection.execute(staging())
        found = store.connection.execute(
            "SELECT file, version, start, stop, quote, status FROM staged ORDER BY file, version, start, stop"
        ).fetchall()
    finally:
        store.close()
    return [
        Mention(file=file, version=version, start=start, end=stop, quote=quote, status=Status(status))
        for file, version, start, stop, quote, status in found
    ]
