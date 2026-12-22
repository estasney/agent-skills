import hashlib
import os
import time
from collections.abc import Callable
from enum import Enum, StrEnum
from pathlib import Path
from typing import Annotated

from pydantic import Discriminator, JsonValue, StringConstraints, Tag

from data_atlas.directives import positions
from data_atlas.inventory import decodes, text_table
from data_atlas.store import (
    BadLimit,
    BuiltIn,
    Candidate,
    Closed,
    Create,
    Duplicate,
    EntityId,
    Mentions,
    RemovedEntity,
    Start,
    Store,
    Text,
    UnknownEntity,
    built_in,
    existing,
    normalized,
    number,
    rows,
    setting,
    text,
    worker_agent,
)

RangeId = Annotated[str, StringConstraints(pattern=r"^R[1-9][0-9]*$")]
ItemRef = Annotated[str, StringConstraints(pattern=r"^M[1-9][0-9]*$")]


class Stage(StrEnum):
    MARK = "mark"
    RESOLVE = "resolve"
    DONE = "done"


class State(Enum):
    MISSING = "missing"
    CHANGED = "changed"
    NOT_TEXT = "not text"


class Item(Closed):
    id: str
    quotes: list[str]
    candidates: list[Candidate]


class Leased(Closed):
    range: RangeId
    stage: Stage
    path: str
    text: str
    items: list[Item]


class Match(Closed):
    item: ItemRef
    entity: EntityId


class New(Closed):
    item: ItemRef
    label: Text
    description: Text


class Matched(Closed):
    match: Match


class Created(Closed):
    create: New


def decision_tag(sent: Matched | Created | JsonValue) -> str | None:
    match sent:
        case Matched():
            return "Matched"
        case Created():
            return "Created"
        case {"match": _, "create": _}:
            return None
        case {"match": _}:
            return "Matched"
        case {"create": _}:
            return "Created"
        case _:
            return None


type Decision = Annotated[
    Annotated[Matched, Tag("Matched")] | Annotated[Created, Tag("Created")],
    Discriminator(
        decision_tag,
        custom_error_type="decision_key",
        custom_error_message="A decision has either the key match or the key create",
    ),
]


class Decided(Closed):
    item: str
    entity: EntityId
    redirected_from: EntityId | None = None


class Resolved(Closed):
    decided: list[Decided]
    undecided: list[str]


class Committed(Closed):
    range: RangeId
    stage: Stage


class Counts(Closed):
    not_leased: int
    held: int
    waiting_for_resolve: int
    done: int
    files_changed: int
    files_missing: int


class Mention(Closed):
    file: EntityId
    version: str
    start: int
    end: int
    quote: str


class Kept(Closed):
    id: str
    range: RangeId
    name: str
    mentions: list[Mention]


class Chunk(Closed):
    id: int
    file: EntityId
    version: str
    start: int
    stop: int


class Held(Closed):
    lease: int
    chunk: Chunk
    path: Path
    text: str
    line: int


class NothingLeft(LookupError):
    pass


class UnknownRange(LookupError):
    pass


class LeaseEnded(LookupError):
    pass


class FileChanged(ValueError):
    pass


class FileMissing(LookupError):
    pass


class MarkClosed(ValueError):
    pass


class MarkOpen(ValueError):
    pass


class RangeDone(ValueError):
    pass


class Undecided(ValueError):
    def __init__(self, leased: str, undecided: list[str]) -> None:
        self.undecided = undecided
        super().__init__(f"{', '.join(undecided)} of {leased} have no decision from this lease")


class UnknownItem(LookupError):
    pass


class Repeated(ValueError):
    pass


class NoItem(LookupError):
    pass


class NotCommitted(ValueError):
    pass


class NotFinished(ValueError):
    pass


class CreatedInCall(ValueError):
    pass


type Refusal = (
    UnknownItem
    | NoItem
    | NotCommitted
    | NotFinished
    | Repeated
    | CreatedInCall
    | UnknownEntity
    | BuiltIn
    | RemovedEntity
    | Duplicate
)


class DecisionsRefused(ValueError):
    def __init__(self, failures: dict[int, Refusal]) -> None:
        self.failures = failures
        super().__init__("; ".join(f"decisions[{index}]: {why}" for index, why in failures.items()))


def workflow() -> list[str]:
    return [
        "CREATE TABLE IF NOT EXISTS chunk (id INTEGER PRIMARY KEY, file TEXT NOT NULL, version TEXT NOT NULL, "
        "start INTEGER NOT NULL, stop INTEGER NOT NULL, UNIQUE (file, version, start)) STRICT",
        "CREATE TABLE IF NOT EXISTS lease (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "chunk INTEGER NOT NULL REFERENCES chunk (id), held_until REAL NOT NULL) STRICT",
        "CREATE INDEX IF NOT EXISTS lease_chunk ON lease (chunk, held_until)",
        "CREATE TABLE IF NOT EXISTS stage_commit (chunk INTEGER NOT NULL REFERENCES chunk (id), "
        "stage TEXT NOT NULL CHECK (stage IN ('mark', 'resolve')), lease INTEGER NOT NULL REFERENCES lease (id), "
        "PRIMARY KEY (chunk, stage)) STRICT",
        "CREATE TABLE IF NOT EXISTS decision (lease INTEGER NOT NULL REFERENCES lease (id), "
        "item INTEGER NOT NULL REFERENCES item (id), entity TEXT NOT NULL, PRIMARY KEY (lease, item)) STRICT",
    ]


def data() -> list[str]:
    return [
        "CREATE TABLE IF NOT EXISTS annotation (id INTEGER PRIMARY KEY, file TEXT NOT NULL, version TEXT NOT NULL, "
        "start INTEGER NOT NULL, stop INTEGER NOT NULL, line INTEGER NOT NULL, exact TEXT NOT NULL, "
        "UNIQUE (file, version, start, stop)) STRICT",
        "CREATE TABLE IF NOT EXISTS item (id INTEGER PRIMARY KEY AUTOINCREMENT, range INTEGER NOT NULL, "
        "name TEXT NOT NULL, UNIQUE (range, name)) STRICT",
        "CREATE TABLE IF NOT EXISTS mention (item INTEGER NOT NULL REFERENCES item (id), "
        "annotation INTEGER NOT NULL REFERENCES annotation (id), PRIMARY KEY (item, annotation)) STRICT",
        "CREATE INDEX IF NOT EXISTS mention_annotation ON mention (annotation)",
    ]


def prepared(store: Store) -> None:
    for table in [*workflow(), *data(), text_table()]:
        store.connection.execute(table)
    if "line" not in {text(found[1]) for found in rows(store.connection, "PRAGMA table_info(annotation)")}:
        lined(store)


def lined(store: Store) -> None:
    store.connection.execute("ALTER TABLE annotation ADD COLUMN line INTEGER")
    for file, version in rows(store.connection, "SELECT DISTINCT file, version FROM annotation"):
        match current(store, text(file), text(version)):
            case (Path(), str(whole)):
                store.connection.executemany(
                    "UPDATE annotation SET line = ? WHERE id = ?",
                    [
                        (line_at(whole, number(start)), number(annotation))
                        for annotation, start in rows(
                            store.connection,
                            "SELECT id, start FROM annotation WHERE file = ? AND version = ?",
                            text(file),
                            text(version),
                        )
                    ],
                )
            case _:
                continue


def moment() -> float:
    return time.time()


def range_max() -> int:
    value = setting("DATA_ATLAS_RANGE_MAX", "20000")
    if not value.is_integer():
        raise BadLimit("DATA_ATLAS_RANGE_MAX", os.environ["DATA_ATLAS_RANGE_MAX"], "it is not a whole number")
    return int(value)


def lease_seconds() -> float:
    return setting("DATA_ATLAS_LEASE_SECONDS", "600")


def line_at(whole: str, offset: int) -> int:
    return whole.count("\n", 0, offset) + 1


def chunks(whole: str, size: int) -> list[tuple[int, int]]:
    found: list[tuple[int, int]] = []
    at = 0
    while at < len(whole):
        stop = at + size
        if stop >= len(whole):
            stop = len(whole)
        elif (line := whole.rfind("\n", at, stop)) >= 0:
            stop = line + 1
        found.append((at, stop))
        at = stop
    return found


def inventory_files(store: Store) -> list[tuple[EntityId, str]]:
    return [
        (text(file), text(version))
        for file, version, _ in rows(
            store.connection,
            "SELECT k.subject, h.value, max(CAST(substr(h.statement, 2) AS INTEGER)) FROM current k JOIN current h ON h.subject = k.subject "
            "AND h.property = ? AND h.value_type = 'string' "
            "WHERE k.property = ? AND k.value_type = 'entity' AND k.value = ? "
            "GROUP BY k.subject ORDER BY CAST(substr(k.subject, 2) AS INTEGER)",
            Start.CONTENT_HASH.value,
            Start.INSTANCE_OF.value,
            Start.FILE.value,
        )
    ]


def listed_as_text(store: Store, file: EntityId, version: str) -> bool | None:
    match rows(store.connection, "SELECT text FROM listed_text WHERE file = ? AND version = ?", file, version):
        case [(found,)]:
            return bool(found)
        case _:
            return None


def current(store: Store, file: EntityId, version: str) -> tuple[Path | None, str | State]:
    path = store.place(file)
    listed = listed_as_text(store, file, version)
    if listed is False:
        return path, State.NOT_TEXT
    if path is None or (not path.exists() and not path.is_symlink()):
        return path, State.MISSING
    if path.is_symlink():
        return path, State.NOT_TEXT if listed is None else State.CHANGED
    if not path.is_file():
        return path, State.CHANGED
    found = path.read_bytes()
    if hashlib.sha256(found).hexdigest() != version:
        return path, State.CHANGED
    if listed is None:
        listed = decodes(found)
        store.connection.execute("INSERT OR IGNORE INTO listed_text VALUES (?, ?, ?)", (file, version, int(listed)))
        if not listed:
            return path, State.NOT_TEXT
    return path, found.decode("utf-8")


def chunk_of(found: tuple[str | int | None, ...]) -> Chunk:
    match found:
        case (int(number), str(file), str(version), int(start), int(stop)):
            return Chunk(id=number, file=file, version=version, start=start, stop=stop)
        case _:
            raise TypeError(found)


def resolve_chunks(store: Store, now: float) -> list[Chunk]:
    return [
        chunk_of(found)
        for found in rows(
            store.connection,
            "SELECT c.id, c.file, c.version, c.start, c.stop FROM chunk c "
            "WHERE EXISTS (SELECT 1 FROM stage_commit s WHERE s.chunk = c.id AND s.stage = 'mark') "
            "AND NOT EXISTS (SELECT 1 FROM stage_commit s WHERE s.chunk = c.id AND s.stage = 'resolve') "
            "AND NOT EXISTS (SELECT 1 FROM lease l WHERE l.chunk = c.id AND l.held_until > ?) "
            "ORDER BY CAST(substr(c.file, 2) AS INTEGER), c.start",
            str(now),
        )
    ]


def first_held(store: Store, found: list[Chunk]) -> Held | None:
    versions = dict(inventory_files(store))
    seen: dict[str, tuple[Path | None, str | State]] = {}
    for each in found:
        if versions.get(each.file) != each.version:
            continue
        if each.file not in seen:
            seen[each.file] = current(store, each.file, each.version)
        match seen[each.file]:
            case (Path() as path, str(whole)):
                return Held(
                    lease=0, chunk=each, path=path, text=whole[each.start : each.stop], line=line_at(whole, each.start)
                )
            case _:
                continue
    return None


def open_chunks(store: Store, now: float) -> list[Chunk]:
    return [
        chunk_of(found)
        for found in rows(
            store.connection,
            "SELECT c.id, c.file, c.version, c.start, c.stop FROM chunk c "
            "WHERE NOT EXISTS (SELECT 1 FROM stage_commit s WHERE s.chunk = c.id AND s.stage = 'mark') "
            "AND NOT EXISTS (SELECT 1 FROM lease l WHERE l.chunk = c.id AND l.held_until > ?) "
            "ORDER BY CAST(substr(c.file, 2) AS INTEGER), c.start",
            str(now),
        )
    ]


def chunked(store: Store) -> set[tuple[str, str]]:
    return {
        (text(file), text(version))
        for file, version in rows(store.connection, "SELECT DISTINCT file, version FROM chunk")
    }


def reopened(store: Store, now: float) -> Held | None:
    return first_held(store, open_chunks(store, now))


def first_new(store: Store, size: int) -> Held | None:
    done = chunked(store)
    for file, version in inventory_files(store):
        if (file, version) in done:
            continue
        match current(store, file, version):
            case (Path() as path, str(whole)) if whole:
                made = [
                    Chunk(
                        id=store.connection.execute(
                            "INSERT INTO chunk (file, version, start, stop) VALUES (?, ?, ?, ?)",
                            (file, version, start, stop),
                        ).lastrowid
                        or 0,
                        file=file,
                        version=version,
                        start=start,
                        stop=stop,
                    )
                    for start, stop in chunks(whole, size)
                ]
                return Held(
                    lease=0,
                    chunk=made[0],
                    path=path,
                    text=whole[made[0].start : made[0].stop],
                    line=line_at(whole, made[0].start),
                )
            case _:
                continue
    return None


def lease_range(database: Path, limit: int = 10) -> Leased:
    size, seconds = range_max(), lease_seconds()
    store = existing(database)
    try:
        with store.transaction():
            prepared(store)
            now = moment()
            match first_held(store, resolve_chunks(store, now)) or reopened(store, now) or first_new(store, size):
                case None:
                    raise NothingLeft("no range is left to lease: every range of a text file is held or done")
                case found:
                    lease = store.connection.execute(
                        "INSERT INTO lease (chunk, held_until) VALUES (?, ?)", (found.chunk.id, now + seconds)
                    ).lastrowid
            if mark_committed(store, found.chunk):
                return Leased(
                    range=f"R{lease}",
                    stage=Stage.RESOLVE,
                    path=str(found.path),
                    text=found.text,
                    items=[shown(store, each, limit) for each in chunk_items(store, found.chunk)],
                )
    finally:
        store.close()
    return Leased(range=f"R{lease}", stage=Stage.MARK, path=str(found.path), text=found.text, items=[])


def number_of(leased: str) -> int:
    return int(leased.removeprefix("R"))


def held(store: Store, leased: str, now: float) -> Held:
    found: list[tuple[object, ...]] = store.connection.execute(
        "SELECT l.held_until, c.id, c.file, c.version, c.start, c.stop FROM lease l JOIN chunk c ON c.id = l.chunk "
        "WHERE l.id = ?",
        (number_of(leased),),
    ).fetchall()
    match found:
        case [(float(until), int(number), str(file), str(version), int(start), int(stop))]:
            chunk = Chunk(id=number, file=file, version=version, start=start, stop=stop)
        case _:
            raise UnknownRange(f"{leased} is not a range that lease_range returned")
    if until <= now:
        raise LeaseEnded(f"the lease on {leased} ended {now - until:.0f} seconds ago")
    match current(store, chunk.file, chunk.version):
        case (Path() as path, str(whole)):
            return Held(
                lease=number_of(leased),
                chunk=chunk,
                path=path,
                text=whole[chunk.start : chunk.stop],
                line=line_at(whole, chunk.start),
            )
        case (path, State.MISSING):
            raise FileMissing(f"{path} is gone since {leased} was leased")
        case (path, _):
            raise FileChanged(f"the bytes of {path} changed since {leased} was leased")


def renewed(store: Store, lease: int, now: float, seconds: float) -> None:
    store.connection.execute("UPDATE lease SET held_until = ? WHERE id = ?", (now + seconds, lease))


def mark_committed(store: Store, chunk: Chunk) -> bool:
    return bool(rows(store.connection, "SELECT 1 FROM stage_commit WHERE chunk = ? AND stage = 'mark'", chunk.id))


def resolve_committed(store: Store, chunk: Chunk) -> bool:
    return bool(rows(store.connection, "SELECT 1 FROM stage_commit WHERE chunk = ? AND stage = 'resolve'", chunk.id))


class Marked(Closed):
    number: int
    name: str
    annotations: list[int]
    quotes: list[str]


def chunk_items(store: Store, chunk: Chunk) -> list[Marked]:
    found: dict[int, Marked] = {}
    for item_number, name, annotation, quote in rows(
        store.connection,
        "SELECT i.id, i.name, a.id, a.exact FROM stage_commit s JOIN item i ON i.range = s.lease "
        "JOIN mention m ON m.item = i.id JOIN annotation a ON a.id = m.annotation "
        "WHERE s.chunk = ? AND s.stage = 'mark' ORDER BY i.id, a.start, a.stop",
        chunk.id,
    ):
        key = number(item_number)
        before = found.get(key) or Marked(number=key, name=text(name), annotations=[], quotes=[])
        found[key] = before.model_copy(
            update={
                "annotations": [*before.annotations, number(annotation)],
                "quotes": sorted({*before.quotes, text(quote)}),
            }
        )
    return list(found.values())


def shown(store: Store, marked: Marked, limit: int) -> Item:
    return Item(id=f"M{marked.number}", quotes=marked.quotes, candidates=store.candidates(marked.name, limit))


def undecided(store: Store, now: Held) -> list[str]:
    decided = {
        number(found) for (found,) in rows(store.connection, "SELECT item FROM decision WHERE lease = ?", now.lease)
    }
    return [f"M{each.number}" for each in chunk_items(store, now.chunk) if each.number not in decided]


def one_id(store: Store, query: str, *args: str | int) -> int:
    match rows(store.connection, query, *args):
        case [(int(found),)]:
            return found
        case found:
            raise LookupError(f"{len(found)} rows for {query}")


def stored(store: Store, now: Held, start: int, end: int) -> str:
    chunk = now.chunk
    quote = now.text[start - chunk.start : end - chunk.start]
    line = now.line + now.text.count("\n", 0, start - chunk.start)
    store.connection.execute(
        "INSERT OR IGNORE INTO annotation (file, version, start, stop, line, exact) VALUES (?, ?, ?, ?, ?, ?)",
        (chunk.file, chunk.version, start, end, line, quote),
    )
    annotation = one_id(
        store,
        "SELECT id FROM annotation WHERE file = ? AND version = ? AND start = ? AND stop = ?",
        chunk.file,
        chunk.version,
        start,
        end,
    )
    name = normalized(quote)
    store.connection.execute("INSERT OR IGNORE INTO item (range, name) VALUES (?, ?)", (now.lease, name))
    item = one_id(store, "SELECT id FROM item WHERE range = ? AND name = ?", now.lease, name)
    store.connection.execute("INSERT OR IGNORE INTO mention VALUES (?, ?)", (item, annotation))
    return name


def item(store: Store, lease: int, name: str, limit: int) -> Item:
    number = one_id(store, "SELECT id FROM item WHERE range = ? AND name = ?", lease, name)
    return Item(
        id=f"M{number}",
        quotes=sorted(
            text(quote)
            for (quote,) in rows(
                store.connection,
                "SELECT DISTINCT a.exact FROM mention m JOIN annotation a ON a.id = m.annotation WHERE m.item = ?",
                number,
            )
        ),
        candidates=store.candidates(name, limit),
    )


def mark(database: Path, leased: str, directives: list[str], limit: int = 10) -> list[Item]:
    seconds = lease_seconds()
    store = existing(database)
    try:
        with store.transaction():
            prepared(store)
            now = moment()
            found = held(store, leased, now)
            if mark_committed(store, found.chunk):
                raise MarkClosed(f"the mark stage of {leased} is committed; it takes no more marks")
            names = {
                stored(store, found, found.chunk.start + each.start, found.chunk.start + each.end): None
                for each in positions(found.text, directives)
            }
            renewed(store, found.lease, now, seconds)
            return [item(store, found.lease, name, limit) for name in names]
    finally:
        store.close()


def commit(database: Path, leased: str) -> Committed:
    seconds = lease_seconds()
    store = existing(database)
    try:
        with store.transaction():
            prepared(store)
            now = moment()
            found = held(store, leased, now)
            if resolve_committed(store, found.chunk):
                raise RangeDone(f"{leased} is done: its mark and resolve stages are committed")
            if mark_committed(store, found.chunk):
                if left := undecided(store, found):
                    raise Undecided(leased, left)
                stage, after = Stage.RESOLVE, Stage.DONE
            else:
                stage, after = Stage.MARK, Stage.RESOLVE
            store.connection.execute("INSERT INTO stage_commit VALUES (?, ?, ?)", (found.chunk.id, stage, found.lease))
            renewed(store, found.lease, now, seconds)
    finally:
        store.close()
    return Committed(range=leased, stage=after)


def decided(store: Store, marked: Marked, decision: Decision) -> Decided:
    holders = store.holders(marked.annotations)
    match decision:
        case Matched(match=Match(entity=entity)):
            store.known(entity)
            target = store.target(entity)
            if built_in(target):
                raise BuiltIn(target)
            if store.removed(target):
                raise RemovedEntity(target)
            store.apply(
                worker_agent(),
                [
                    *(Mentions(entity=holder, remove=held) for holder, held in holders.items() if holder != target),
                    Mentions(entity=target, add=marked.annotations, add_aliases=marked.quotes),
                ],
            )
            return Decided(
                item=f"M{marked.number}", entity=target, redirected_from=None if target == entity else entity
            )
        case Created(create=New(label=label, description=description)):
            touched = store.apply(
                worker_agent(),
                [
                    *(Mentions(entity=holder, remove=held) for holder, held in holders.items()),
                    Create(
                        label=label,
                        description=description,
                        aliases=[each for each in marked.quotes if each != label],
                        mentions=marked.annotations,
                    ),
                ],
            )
            return Decided(item=f"M{marked.number}", entity=touched[-1])


def item_of(decision: Decision) -> str:
    match decision:
        case Matched(match=Match(item=item)) | Created(create=New(item=item)):
            return item


def once(sent: list[str], name: str) -> str:
    if sent.count(name) > 1:
        raise Repeated(f"{name} has more than one decision in this call")
    return name


def explained(why: Refusal, creators: dict[EntityId, int]) -> Refusal:
    match why:
        case Duplicate(entity=entity) if entity in creators:
            return CreatedInCall(
                f"decisions[{creators[entity]}] in this call creates an entity with this label and description"
            )
        case _:
            return why


def all_decided(store: Store, decisions: list[Decision], marked: Callable[[str], Marked]) -> list[Decided]:
    sent = [item_of(each) for each in decisions]
    failures: dict[int, Refusal] = {}
    made: list[Decided] = []
    creators: dict[EntityId, int] = {}
    for index, (name, decision) in enumerate(zip(sent, decisions, strict=True)):
        store.connection.execute("SAVEPOINT decision")
        try:
            done = decided(store, marked(once(sent, name)), decision)
            made.append(done)
            match decision:
                case Created():
                    creators[done.entity] = index
                case Matched():
                    pass
        except (
            UnknownItem,
            NoItem,
            NotCommitted,
            NotFinished,
            Repeated,
            UnknownEntity,
            BuiltIn,
            RemovedEntity,
            Duplicate,
        ) as why:
            failures[index] = explained(why, creators)
            store.connection.execute("ROLLBACK TO decision")
        store.connection.execute("RELEASE decision")
    if failures:
        raise DecisionsRefused(failures)
    return made


def chosen(known: dict[str, Marked], name: str, leased: str) -> Marked:
    if name not in known:
        raise UnknownItem(f"{name} is not an item of {leased}")
    return known[name]


def finished(store: Store, name: str) -> Marked:
    match rows(
        store.connection,
        "SELECT i.id, i.name, m.chunk, r.chunk FROM item i JOIN lease l ON l.id = i.range "
        "LEFT JOIN stage_commit m ON m.chunk = l.chunk AND m.stage = 'mark' AND m.lease = l.id "
        "LEFT JOIN stage_commit r ON r.chunk = l.chunk AND r.stage = 'resolve' WHERE i.id = ?",
        name.removeprefix("M"),
    ):
        case []:
            raise NoItem(f"{name} is not an item in the database")
        case [(_, _, None, _)]:
            raise NotCommitted(f"{name} comes from a mark stage that was not committed")
        case [(_, _, _, None)]:
            raise NotFinished(f"the range of {name} is not finished; {name} is decided with resolve under its lease")
        case [(int(item_number), str(spelled), _, _)]:
            found = rows(
                store.connection,
                "SELECT a.id, a.exact FROM mention m JOIN annotation a ON a.id = m.annotation "
                "WHERE m.item = ? ORDER BY a.start, a.stop",
                item_number,
            )
            return Marked(
                number=item_number,
                name=spelled,
                annotations=[number(annotation) for annotation, _ in found],
                quotes=sorted({text(quote) for _, quote in found}),
            )
        case other:
            raise TypeError(other)


def resolve(database: Path, leased: str, decisions: list[Decision]) -> Resolved:
    seconds = lease_seconds()
    store = existing(database)
    try:
        with store.transaction():
            prepared(store)
            now = moment()
            found = held(store, leased, now)
            if resolve_committed(store, found.chunk):
                raise RangeDone(f"{leased} is done: its resolve stage is committed")
            if not mark_committed(store, found.chunk):
                raise MarkOpen(f"the mark stage of {leased} is not committed; commit it before resolve")
            known = {f"M{each.number}": each for each in chunk_items(store, found.chunk)}
            made = all_decided(store, decisions, lambda name: chosen(known, name, leased))
            store.connection.executemany(
                "INSERT OR REPLACE INTO decision VALUES (?, ?, ?)",
                [(found.lease, known[each.item].number, each.entity) for each in made],
            )
            renewed(store, found.lease, now, seconds)
            return Resolved(decided=made, undecided=undecided(store, found))
    finally:
        store.close()


def revise(database: Path, decisions: list[Decision]) -> list[Decided]:
    store = existing(database)
    try:
        with store.transaction():
            prepared(store)
            return all_decided(store, decisions, lambda name: finished(store, name))
    finally:
        store.close()


def chunk_counts(store: Store, file: str, version: str, now: float) -> Counts:
    match rows(
        store.connection,
        "SELECT "
        "count(*) FILTER (WHERE r.stage IS NOT NULL), "
        "count(*) FILTER (WHERE r.stage IS NULL AND l.chunk IS NOT NULL), "
        "count(*) FILTER (WHERE r.stage IS NULL AND l.chunk IS NULL AND m.stage IS NOT NULL), "
        "count(*) FILTER (WHERE r.stage IS NULL AND l.chunk IS NULL AND m.stage IS NULL) "
        "FROM chunk c "
        "LEFT JOIN stage_commit r ON r.chunk = c.id AND r.stage = 'resolve' "
        "LEFT JOIN stage_commit m ON m.chunk = c.id AND m.stage = 'mark' "
        "LEFT JOIN (SELECT DISTINCT chunk FROM lease WHERE held_until > ?) l ON l.chunk = c.id "
        "WHERE c.file = ? AND c.version = ?",
        str(now),
        file,
        version,
    ):
        case [(int(done), int(busy), int(waiting), int(left))]:
            return Counts(
                not_leased=left, held=busy, waiting_for_resolve=waiting, done=done, files_changed=0, files_missing=0
            )
        case found:
            raise TypeError(found)


def file_counts(store: Store, file: str, version: str, done: set[tuple[str, str]], size: int, now: float) -> Counts:
    match current(store, file, version):
        case (_, State.MISSING):
            return Counts(not_leased=0, held=0, waiting_for_resolve=0, done=0, files_changed=0, files_missing=1)
        case (_, State.CHANGED):
            return Counts(not_leased=0, held=0, waiting_for_resolve=0, done=0, files_changed=1, files_missing=0)
        case (_, str(whole)) if (file, version) not in done:
            return Counts(
                not_leased=len(chunks(whole, size)),
                held=0,
                waiting_for_resolve=0,
                done=0,
                files_changed=0,
                files_missing=0,
            )
        case (_, str()):
            return chunk_counts(store, file, version, now)
        case _:
            return Counts(not_leased=0, held=0, waiting_for_resolve=0, done=0, files_changed=0, files_missing=0)


def status(database: Path) -> Counts:
    size = range_max()
    store = existing(database)
    try:
        with store.transaction():
            prepared(store)
            now = moment()
            done = chunked(store)
            each = [file_counts(store, file, version, done, size, now) for file, version in inventory_files(store)]
    finally:
        store.close()
    return Counts(**{name: sum(getattr(counted, name) for counted in each) for name in Counts.model_fields})


def items(database: Path) -> list[Kept]:
    store = existing(database)
    try:
        with store.transaction():
            prepared(store)
            found = rows(
                store.connection,
                "SELECT i.id, i.range, i.name, a.file, a.version, a.start, a.stop, a.exact FROM item i "
                "JOIN stage_commit s ON s.lease = i.range AND s.stage = 'mark' "
                "JOIN mention m ON m.item = i.id JOIN annotation a ON a.id = m.annotation "
                "ORDER BY i.id, a.start, a.stop",
            )
    finally:
        store.close()
    kept: dict[int, Kept] = {}
    for kept_id, lease, name, file, version, start, stop, quote in found:
        match kept_id, lease, name, file, version, start, stop, quote:
            case int(), int(), str(), str(), str(), int(), int(), str():
                mention = Mention(file=file, version=version, start=start, end=stop, quote=quote)
                before = kept.get(kept_id)
                kept[kept_id] = Kept(
                    id=f"M{kept_id}",
                    range=f"R{lease}",
                    name=name,
                    mentions=[*(before.mentions if before else []), mention],
                )
            case _:
                raise TypeError(kept_id)
    return list(kept.values())
