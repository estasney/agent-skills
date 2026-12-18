import base64
import json
import time
from collections import Counter
from collections.abc import Iterable, Sequence
from pathlib import PurePosixPath
from typing import NamedTuple, Protocol
from urllib.parse import urlsplit
from urllib.request import url2pathname

from pydantic import BaseModel, ConfigDict, Field

from data_atlas.config import settings
from data_atlas.inventory import body_table, text_table
from data_atlas.store import Agent, Start, Store


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Page[T](Closed):
    model_config = ConfigDict(extra="forbid", frozen=True, serialize_by_alias=True)

    items: list[T]
    next_cursor: str | None = Field(default=None, serialization_alias="nextCursor")


class Text(NamedTuple):
    file: str
    version: str
    path: str
    length: int


class OpenScope(NamedTuple):
    scope: str
    open: int


class ScopePicker(Protocol):
    def pick(self, open_scopes: Sequence[OpenScope]) -> str: ...


class MostOpen:
    def pick(self, open_scopes: Sequence[OpenScope]) -> str:
        return max(open_scopes, key=lambda each: each.open).scope


class NothingOpen(LookupError):
    pass


class BadCursor(ValueError):
    pass


def pickers() -> dict[str, ScopePicker]:
    return {"most_open": MostOpen()}


def picker() -> ScopePicker:
    name = settings().scope_picker
    if name not in pickers():
        raise ValueError(f"DATA_ATLAS_SCOPE_PICKER must be one of {sorted(pickers())}, not {name!r}")
    return pickers()[name]


def model() -> Agent:
    return Agent(kind="SoftwareAgent", name="model")


def person() -> Agent:
    return Agent(kind="Person", name="user")


def clock() -> float:
    return time.time()


def tables() -> list[str]:
    return [
        text_table(),
        body_table(),
        "CREATE TABLE IF NOT EXISTS lease (id INTEGER PRIMARY KEY, step TEXT NOT NULL, issued REAL NOT NULL, "
        "until REAL NOT NULL) STRICT",
        "CREATE TABLE IF NOT EXISTS lease_item (lease INTEGER NOT NULL, step TEXT NOT NULL, key TEXT NOT NULL, "
        "completed INTEGER NOT NULL DEFAULT 0 CHECK (completed IN (0, 1)), PRIMARY KEY (lease, key)) STRICT",
        "CREATE INDEX IF NOT EXISTS lease_item_key ON lease_item (step, key, lease)",
        "CREATE TABLE IF NOT EXISTS range (id INTEGER PRIMARY KEY, file TEXT NOT NULL, version TEXT NOT NULL, "
        "start INTEGER NOT NULL, stop INTEGER NOT NULL, "
        "marked INTEGER NOT NULL CHECK (marked IN (0, 1)), result TEXT) STRICT",
        "CREATE INDEX IF NOT EXISTS range_text ON range (file, version, start)",
        "CREATE TABLE IF NOT EXISTS span (id INTEGER PRIMARY KEY, range INTEGER NOT NULL, file TEXT NOT NULL, "
        "version TEXT NOT NULL, start INTEGER NOT NULL, stop INTEGER NOT NULL, quote TEXT NOT NULL, "
        "item INTEGER, record TEXT, entity TEXT, "
        "status TEXT NOT NULL CHECK (status IN ('open', 'waiting', 'linked', 'dropped')), "
        "UNIQUE (file, version, start, stop)) STRICT",
        "CREATE INDEX IF NOT EXISTS span_item ON span (item)",
        "CREATE TABLE IF NOT EXISTS item (id INTEGER PRIMARY KEY, scope TEXT NOT NULL, form TEXT NOT NULL, "
        "offered TEXT NOT NULL, UNIQUE (scope, form)) STRICT",
        "CREATE TABLE IF NOT EXISTS decision (item INTEGER PRIMARY KEY, entity TEXT NOT NULL, "
        "candidates TEXT NOT NULL, number INTEGER NOT NULL) STRICT",
        "CREATE TABLE IF NOT EXISTS assigned (entity TEXT PRIMARY KEY, class TEXT NOT NULL, "
        "classes TEXT NOT NULL, statement TEXT NOT NULL) STRICT",
    ]


def prepared(store: Store) -> None:
    for table in tables():
        store.connection.execute(table)


def parents(store: Store) -> dict[str, str]:
    return dict(
        store.connection.execute(
            "SELECT subject, value FROM current WHERE property = ? AND value_type = 'entity' "
            "ORDER BY CAST(substr(statement, 2) AS INTEGER) DESC",
            (Start.PART_OF.value,),
        )
    )


def chain(entity: str, up: dict[str, str]) -> list[str]:
    found = [entity]
    while (parent := up.get(found[-1])) is not None and parent not in found:
        found.append(parent)
    return found


def under(entity: str, scope: str | None, up: dict[str, str]) -> bool:
    return scope is None or scope in chain(entity, up)


def location_name(store: Store, file: str) -> str | None:
    found = store.connection.execute(
        "SELECT value FROM current WHERE subject = ? AND property = ? AND value_type = 'string'",
        (file, Start.LOCATION.value),
    ).fetchone()
    return None if found is None else PurePosixPath(url2pathname(urlsplit(str(found[0])).path)).name


def texts(store: Store, scope: str | None) -> list[Text]:
    if scope is not None:
        store.known(scope)
    up = parents(store)
    found = [
        Text(file, version, location_name(store, file) or path if path == "." else path, length)
        for file, version, path, length in store.connection.execute(
            "SELECT k.subject, h.value, p.value, length(t.body) FROM current k "
            "JOIN current h ON h.subject = k.subject AND h.property = ? AND h.value_type = 'string' "
            "JOIN current p ON p.subject = k.subject AND p.property = ? AND p.value_type = 'string' "
            "JOIN text t ON t.version = h.value "
            "WHERE k.property = ? AND k.value_type = 'entity' AND k.value = ?",
            (Start.CONTENT_HASH.value, Start.PATH.value, Start.INSTANCE_OF.value, Start.FILE.value),
        )
        if under(file, scope, up)
    ]
    return sorted(found, key=lambda each: (each.path, int(each.file[1:])))


def ordered(totals: dict[str, int]) -> list[OpenScope]:
    return [
        OpenScope(scope, count) for scope, count in sorted(totals.items(), key=lambda each: int(each[0][1:])) if count
    ]


def summed(units: Iterable[tuple[str, int]], up: dict[str, str]) -> list[OpenScope]:
    totals: Counter[str] = Counter()
    for file, count in units:
        for scope in chain(file, up):
            totals[scope] += count
    return ordered(totals)


def distinct(units: Iterable[tuple[str, str]], up: dict[str, str]) -> list[OpenScope]:
    keys: dict[str, set[str]] = {}
    for file, key in units:
        for scope in chain(file, up):
            keys.setdefault(scope, set()).add(key)
    return ordered({scope: len(found) for scope, found in keys.items()})


def chosen(store: Store, scope: str | None, open_scopes: list[OpenScope], step: str) -> str:
    if scope is not None:
        store.known(scope)
        return scope
    if not open_scopes:
        raise NothingOpen(f"the {step} step has nothing open")
    return picker().pick(open_scopes)


def encoded_cursor(position: str) -> str:
    return base64.urlsafe_b64encode(json.dumps({"after": position}).encode()).decode()


def decoded_cursor(cursor: str | None) -> str | None:
    if cursor is None:
        return None
    try:
        match json.loads(base64.urlsafe_b64decode(cursor.encode())):
            case {"after": str() as position}:
                return position
            case _:
                raise BadCursor("the cursor is not one this server returned")
    except (ValueError, UnicodeDecodeError) as wrong:
        raise BadCursor("the cursor is not one this server returned") from wrong
