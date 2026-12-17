import hashlib
from enum import StrEnum
from pathlib import Path
from typing import Annotated
from urllib.parse import unquote_to_bytes

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from data_atlas.inventory import content, resolved, source_of
from data_atlas.store import EntityId, Store, store_path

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


def entity_of(store: Store, location: Path, path: str) -> tuple[EntityId, Path]:
    root = resolved(location)
    source = source_of(store, root)
    if source is None:
        raise FileNotFoundError(f"not surveyed: {root}")
    found = [entity for entity, entry, _ in store.files(source) if entry == path]
    match found:
        case [entity]:
            return entity, root / path
        case _:
            raise NotListed(f"{path} is not a file in the listing of {root}")


def decoded(path: str, data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as wrong:
        raise NotText(f"{path} is not UTF-8 text") from wrong


def read(workspace: Path, location: Path, path: str) -> Text:
    store = existing(workspace)
    try:
        _, on_disk = entity_of(store, location, path)
    finally:
        store.close()
    data = content(on_disk)
    return Text(text=decoded(path, data), version=hashlib.sha256(data).hexdigest())


def mark(workspace: Path, location: Path, path: str, version: str, fragments: list[str]) -> Marked:
    store = existing(workspace)
    try:
        with store.transaction():
            store.connection.execute(staging())
            file, on_disk = entity_of(store, location, path)
            data = content(on_disk)
            current = hashlib.sha256(data).hexdigest()
            if current != version:
                raise StaleVersion(f"version {version} of {path} is not current; the current version is {current}")
            text = decoded(path, data)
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
