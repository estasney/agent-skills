import json

from pydantic import Field

from data_atlas.config import settings
from data_atlas.fragments import BadFragment, Position, Unmatched, position
from data_atlas.leases import Counts, Held, Lease, checked, complete, held, issue
from data_atlas.store import Store
from data_atlas.work import Closed, NothingOpen, Text, chosen, clock, parents, prepared, summed, texts


class Range(Closed):
    path: str
    version: str
    start: int
    end: int
    text: str


class Failed(Closed):
    fragment: str
    reason: str


class MarkResult(Closed):
    stored: int
    failed: list[Failed] = Field(default_factory=list)


class Cover(Closed):
    id: int
    start: int
    stop: int
    marked: bool
    held: Held


def step() -> str:
    return "mark"


def covers(store: Store, text: Text, now: float) -> list[Cover]:
    return [
        Cover(
            id=found,
            start=start,
            stop=stop,
            marked=bool(marked),
            held="free" if marked else held(store, step(), str(found), now),
        )
        for found, start, stop, marked in store.connection.execute(
            "SELECT id, start, stop, marked FROM range WHERE file = ? AND version = ? ORDER BY start, id",
            (text.file, text.version),
        )
    ]


def at_line_end(whole: str, start: int, stop: int, bound: int) -> tuple[int, int]:
    if stop >= bound:
        return start, stop
    line = whole.rfind("\n", start, stop)
    return (start, line + 1) if line >= start else (start, stop)


def next_piece(whole: str, found: list[Cover], limit: int) -> Cover | tuple[int, int] | None:
    at = 0
    for each in found:
        if each.start > at:
            return at_line_end(whole, at, min(each.start, at + limit), each.start)
        if not each.marked and each.held == "free" and each.stop > at:
            return each
        at = max(at, each.stop)
    return at_line_end(whole, at, min(len(whole), at + limit), len(whole)) if at < len(whole) else None


def open_points(text: Text, found: list[Cover]) -> int:
    at = 0
    total = 0
    for each in found:
        if each.start > at:
            total += each.start - at
        if not each.marked and each.held == "free" and each.stop > at:
            total += each.stop - max(at, each.start)
        at = max(at, each.stop)
    return total + max(0, text.length - at)


def state(text: Text, found: list[Cover]) -> str | None:
    if open_points(text, found):
        return "open"
    if any(each.held == "leased" for each in found):
        return "leased"
    if any(each.held == "failed" for each in found):
        return "failed"
    return None


def body(store: Store, version: str) -> str:
    match store.connection.execute("SELECT body FROM text WHERE version = ?", (version,)).fetchall():
        case [(found,)]:
            return found
        case _:
            raise NothingOpen(f"no stored text for version {version}")


def remaining_texts(store: Store, scope: str | None, now: float) -> Counts:
    prepared(store)
    states = [state(each, covers(store, each, now)) for each in texts(store, scope)]
    return Counts(open=states.count("open"), leased=states.count("leased"), failed=states.count("failed"))


def lease_range(store: Store, scope: str | None) -> Lease[Range]:
    limit = settings().range_max
    now = clock()
    with store.transaction():
        prepared(store)
        measured = [(each, covers(store, each, now)) for each in texts(store, None)]
        units = [(each.file, open_points(each, found)) for each, found in measured]
        scope = chosen(store, scope, summed(units, parents(store)), "mark")
        inside = {each.file for each in texts(store, scope)}
        for each, found in measured:
            if each.file not in inside:
                continue
            whole = body(store, each.version)
            match next_piece(whole, found, limit):
                case None:
                    continue
                case Cover(id=made, start=start, stop=stop):
                    pass
                case (start, stop):
                    made = store.connection.execute(
                        "INSERT INTO range (file, version, start, stop, marked) VALUES (?, ?, ?, ?, 0)",
                        (each.file, each.version, start, stop),
                    ).lastrowid
            return Lease[Range](
                id=issue(store, step(), [str(made)], now),
                items=Range(path=each.path, version=each.version, start=start, end=stop, text=whole[start:stop]),
            )
    raise NothingOpen(f"no text under {scope} has open code points")


def resolved(text: str, start: int, fragment: str) -> Position | Failed:
    try:
        spot = position(text, fragment)
    except (BadFragment, Unmatched) as why:
        return Failed(fragment=fragment, reason=str(why))
    return Position(start + spot.start, start + spot.end)


def split(spots: list[Position | Failed]) -> tuple[list[Position], list[Failed]]:
    kept: list[Position] = []
    failed: list[Failed] = []
    for each in spots:
        match each:
            case Failed():
                failed.append(each)
            case Position() if each not in kept:
                kept.append(each)
            case _:
                pass
    return kept, failed


def mark_range(store: Store, lease: str, fragments: list[str]) -> MarkResult:
    now = clock()
    with store.transaction():
        prepared(store)
        [key] = checked(store, step(), lease, now)
        found, file, version, start, stop, result = store.connection.execute(
            "SELECT id, file, version, start, stop, result FROM range WHERE id = ?", (int(key),)
        ).fetchone()
        if result is not None:
            return MarkResult.model_validate_json(result)
        whole = body(store, version)
        kept, failed = split([resolved(whole[start:stop], start, fragment) for fragment in fragments])
        stored = sum(
            store.connection.execute(
                "INSERT OR IGNORE INTO span (range, file, version, start, stop, quote, status) "
                "VALUES (?, ?, ?, ?, ?, ?, 'open')",
                (found, file, version, spot.start, spot.end, whole[spot.start : spot.end]),
            ).rowcount
            for spot in kept
        )
        made = MarkResult(stored=stored, failed=failed)
        store.connection.execute(
            "UPDATE range SET marked = 1, result = ? WHERE id = ?", (json.dumps(made.model_dump(mode="json")), found)
        )
        complete(store, lease, key)
    return made
