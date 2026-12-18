import hashlib
import json

from pydantic import Field

from data_atlas.config import settings
from data_atlas.fragments import BadFragment, Position, Unmatched, position
from data_atlas.store import Store
from data_atlas.work import Closed, NothingOpen, Text, chosen, clock, parents, prepared, summed, texts


class Range(Closed):
    id: str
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


class UnknownRange(LookupError):
    pass


class TextChanged(ValueError):
    pass


class Cover(Closed):
    id: int
    start: int
    stop: int
    held_until: float
    marked: bool


def covers(store: Store, text: Text) -> list[Cover]:
    return [
        Cover(id=found, start=start, stop=stop, held_until=held_until, marked=bool(marked))
        for found, start, stop, held_until, marked in store.connection.execute(
            "SELECT id, start, stop, held_until, marked FROM range WHERE file = ? AND version = ? ORDER BY start, id",
            (text.file, text.version),
        )
    ]


def at_line_end(whole: str, start: int, stop: int, bound: int) -> tuple[int, int]:
    if stop >= bound:
        return start, stop
    line = whole.rfind("\n", start, stop)
    return (start, line + 1) if line >= start else (start, stop)


def next_piece(whole: str, found: list[Cover], now: float, limit: int) -> Cover | tuple[int, int] | None:
    at = 0
    for each in found:
        if each.start > at:
            return at_line_end(whole, at, min(each.start, at + limit), each.start)
        if not each.marked and each.held_until <= now and each.stop > at:
            return each
        at = max(at, each.stop)
    return at_line_end(whole, at, min(len(whole), at + limit), len(whole)) if at < len(whole) else None


def unmarked(text: Text, found: list[Cover]) -> int:
    at = 0
    total = 0
    for each in found:
        if each.start > at:
            total += each.start - at
        if not each.marked and each.stop > at:
            total += each.stop - max(at, each.start)
        at = max(at, each.stop)
    return total + max(0, text.length - at)


def open_points(text: Text, found: list[Cover], now: float) -> int:
    at = 0
    total = 0
    for each in found:
        if each.start > at:
            total += each.start - at
        if not each.marked and each.held_until <= now and each.stop > at:
            total += each.stop - max(at, each.start)
        at = max(at, each.stop)
    return total + max(0, text.length - at)


def body(store: Store, version: str) -> str:
    match store.connection.execute("SELECT body FROM text WHERE version = ?", (version,)).fetchall():
        case [(found,)]:
            return found
        case _:
            raise UnknownRange(f"no stored text for version {version}")


def remaining_texts(store: Store, scope: str | None) -> int:
    prepared(store)
    return sum(1 for each in texts(store, scope) if unmarked(each, covers(store, each)))


def lease_range(store: Store, scope: str | None) -> Range:
    chosen_settings = settings()
    now = clock()
    with store.transaction():
        prepared(store)
        listed = texts(store, None)
        measured = [(each, covers(store, each)) for each in listed]
        units = [(each.file, open_points(each, found, now)) for each, found in measured]
        scope = chosen(store, scope, summed(units, parents(store)), "mark")
        inside = {each.file for each in texts(store, scope)}
        for each, found in measured:
            if each.file not in inside:
                continue
            whole = body(store, each.version)
            match next_piece(whole, found, now, chosen_settings.range_max):
                case None:
                    continue
                case Cover(id=found_id, start=start, stop=stop):
                    store.connection.execute(
                        "UPDATE range SET held_until = ? WHERE id = ?", (now + chosen_settings.lease_seconds, found_id)
                    )
                    made = found_id
                case (start, stop):
                    made = store.connection.execute(
                        "INSERT INTO range (file, version, start, stop, held_until, marked) VALUES (?, ?, ?, ?, ?, 0)",
                        (each.file, each.version, start, stop, now + chosen_settings.lease_seconds),
                    ).lastrowid
            return Range(
                id=str(made),
                path=each.path,
                version=each.version,
                start=start,
                end=stop,
                text=whole[start:stop],
            )
        held = [
            cover.held_until
            for each, found in measured
            if each.file in inside
            for cover in found
            if not cover.marked and cover.held_until > now
        ]
    if held:
        raise NothingOpen(
            f"every open range under {scope} is leased; the first lease ends at {min(held):.0f} (Unix time)"
        )
    raise NothingOpen(f"no text under {scope} has open code points")


def range_row(store: Store, range_id: str) -> tuple[int, str, str, int, int, str | None]:
    match (
        range_id.isdigit()
        and store.connection.execute(
            "SELECT id, file, version, start, stop, result FROM range WHERE id = ?", (int(range_id),)
        ).fetchall()
    ):
        case [(found, file, version, start, stop, result)]:
            return found, file, version, start, stop, result
        case _:
            raise UnknownRange(f"no range {range_id!r}")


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


def mark_range(store: Store, range_id: str, fragments: list[str]) -> MarkResult:
    with store.transaction():
        prepared(store)
        found, file, version, start, stop, result = range_row(store, range_id)
        if result is not None:
            return MarkResult.model_validate_json(result)
        whole = body(store, version)
        if hashlib.sha256(whole.encode("utf-8")).hexdigest() != version:
            raise TextChanged(f"the stored text no longer matches version {version}")
        text = whole[start:stop]
        kept, failed = split([resolved(text, start, fragment) for fragment in fragments])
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
    return made
