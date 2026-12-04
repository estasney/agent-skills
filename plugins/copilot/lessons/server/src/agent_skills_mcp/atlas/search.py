import asyncio
import hashlib
import logging
import re
from collections import defaultdict
from collections.abc import Coroutine, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import Protocol, assert_never

from sqlalchemy import Connection, Engine

from agent_skills_mcp.atlas.claims import Claim
from agent_skills_mcp.atlas.index import find_things
from agent_skills_mcp.atlas.queries.search import (
    claims_in_force_select,
    stamp_select,
    storing_assets_select,
    things_select,
)
from agent_skills_mcp.atlas.refs import (
    AnyRef,
    CodebaseRef,
    ConceptRef,
    DatasetRef,
    FieldRef,
    ProcessRef,
    RuleRef,
    SystemRef,
    key_of,
    name_of,
    parse_key,
)
from agent_skills_mcp.atlas.render import one_line
from agent_skills_mcp.atlas.statements import (
    Access,
    AnyStatement,
    CodebaseDeclaration,
    ConceptDeclaration,
    ConceptRelation,
    DatasetDeclaration,
    Derivation,
    Description,
    FieldDeclaration,
    Formula,
    Gap,
    Match,
    Meaning,
    Name,
    ProcessDeclaration,
    Relationship,
    RuleDeclaration,
    RuleScope,
    SystemDeclaration,
)


class ThingKind(StrEnum):
    system = "system"
    codebase = "codebase"
    dataset = "dataset"
    field = "field"
    process = "process"
    concept = "concept"
    rule = "rule"


def entry_id(key: str) -> str:
    """`t-` and 16 hexadecimal digits of a SHA-256 hash of the key: an id that the search index accepts."""
    return f"t-{hashlib.sha256(key.encode()).hexdigest()[:16]}"


@dataclass(frozen=True)
class SearchEntry:
    """What the search index holds of one thing."""

    key: str
    kind: ThingKind
    system: str | None
    text: str


@dataclass(frozen=True)
class Stamp:
    """The records that the index was built from: counts and the newest recorded time."""

    claims: int
    verdicts: int
    readings: int
    newest: str | None

    @property
    def text(self) -> str:
        return f"{self.claims} claims, {self.verdicts} verdicts, {self.readings} readings, newest {self.newest}"


class ThingSearch(Protocol):
    """A search index of things by meaning. The database is the record; the index is a cache of it."""

    async def replace(self, entries: Sequence[SearchEntry]) -> None:
        """Delete the entries of these keys, then add them."""
        ...

    async def remove(self, keys: Sequence[str]) -> None: ...

    async def clear(self) -> None:
        """Remove every entry and the stamp."""
        ...

    async def search(self, queries: Sequence[str], kinds: Sequence[ThingKind], limit: int) -> list[str]:
        """Keys, best first, for all queries at once. No kinds: every kind."""
        ...

    async def read_stamp(self) -> str | None: ...

    async def write_stamp(self, stamp: str) -> None: ...

    async def aclose(self) -> None: ...


def name_words(name: str) -> list[str]:
    """Lower-case words of a name, split at `_`, `-`, `/`, white space and camel case."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)
    return [word.lower() for word in re.split(r"[\s_/-]+", spaced) if word]


def own_names(ref: AnyRef) -> tuple[str, ...]:
    """The names of the key below its system or codebase."""
    match ref:
        case DatasetRef() | ProcessRef():
            return ref.path
        case FieldRef():
            return (*ref.path, ref.field)
        case SystemRef() | CodebaseRef() | ConceptRef() | RuleRef():
            return (name_of(ref),)
        case _:
            assert_never(ref)


def system_of(ref: AnyRef) -> str | None:
    match ref:
        case SystemRef() | DatasetRef() | FieldRef():
            return ref.system
        case ProcessRef(home=SystemRef(system=system)):
            return system
        case ProcessRef() | CodebaseRef() | ConceptRef() | RuleRef():
            return None
        case _:
            assert_never(ref)


@dataclass(frozen=True)
class OwnTexts:
    """
    The text that the claims in force give one thing: its names, its descriptions (a concept's definition and a
    rule's description among them), details such as a data type or an expression, and the concepts it stores.
    """

    names: tuple[str, ...]
    descriptions: tuple[str, ...]
    details: tuple[str, ...]
    stored: tuple[tuple[str, Match], ...]


def own_texts(key: str, statements: Iterable[AnyStatement]) -> OwnTexts:
    names: list[str] = []
    descriptions: list[str] = []
    details: list[str] = []
    stored: list[tuple[str, Match]] = []
    for statement in statements:
        match statement:
            case Name(subject=subject, name=name) if key_of(subject) == key:
                names.append(name)
            case Description(subject=subject, text=text) if key_of(subject) == key:
                descriptions.append(text)
            case ConceptDeclaration(ref=ref, definition=definition) if key_of(ref) == key:
                descriptions.append(definition)
            case RuleDeclaration(ref=ref, description=description, expression=expression) if key_of(ref) == key:
                descriptions.append(description)
                details.extend(() if expression is None else (expression,))
            case FieldDeclaration(ref=ref, data_type=data_type) if key_of(ref) == key:
                details.extend(() if data_type is None else (data_type,))
            case Formula(concept=concept, expression=expression) if key_of(concept) == key:
                details.append(expression)
            case Meaning(asset=asset, concept=concept, match=match) if key_of(asset) == key:
                stored.append((key_of(concept), match))
            case (
                SystemDeclaration()
                | CodebaseDeclaration()
                | DatasetDeclaration()
                | ProcessDeclaration()
                | FieldDeclaration()
                | ConceptDeclaration()
                | RuleDeclaration()
                | Name()
                | Description()
                | Derivation()
                | Access()
                | Meaning()
                | ConceptRelation()
                | Relationship()
                | RuleScope()
                | Formula()
                | Gap()
            ):
                pass
            case _:
                assert_never(statement)
    return OwnTexts(
        names=tuple(dict.fromkeys(names)),
        descriptions=tuple(dict.fromkeys(descriptions)),
        details=tuple(dict.fromkeys(details)),
        stored=tuple(dict.fromkeys(stored)),
    )


def entry_text(ref: AnyRef, statements: Iterable[AnyStatement], definitions: Mapping[str, str]) -> str:
    """
    The text of a thing's entry, from its claims in force only: its kind, the words of its names, the names and
    descriptions that claims give it, its details, and the concepts it stores. A field also gets the definition of
    each concept it stores. `definitions` holds the definition of each stored concept, by key.
    """
    own = own_texts(key_of(ref), statements)

    def concept_parts(concept: str) -> list[str]:
        words = " ".join(name_words(name_of(parse_key(concept))))
        match ref:
            case FieldRef():
                return [words, *([definitions[concept]] if concept in definitions else [])]
            case DatasetRef():
                return [words]
            case SystemRef() | CodebaseRef() | ProcessRef() | ConceptRef() | RuleRef():
                return []
            case _:
                assert_never(ref)

    parts = [
        ref.kind,
        " ".join(word for name in own_names(ref) for word in name_words(name)),
        *own.names,
        *own.descriptions,
        *own.details,
        *(part for concept, _ in own.stored for part in concept_parts(concept)),
    ]
    return ". ".join(dict.fromkeys(one_line(part).rstrip(".") for part in parts if part.strip(" .")))


def statements_about(connection: Connection, keys: Sequence[str] | None) -> dict[str, list[AnyStatement]]:
    """The statements of the claims in force about each key, or about every thing, oldest first."""
    about: defaultdict[str, list[AnyStatement]] = defaultdict(list)
    for key, record in connection.execute(claims_in_force_select(keys)):
        about[key].append(Claim.model_validate_json(record).statement)
    return about


def concept_definitions(connection: Connection, concepts: Iterable[str]) -> dict[str, str]:
    """The definition of each concept in force, by key: the oldest declaration's."""
    definitions: dict[str, str] = {}
    for key, statements in statements_about(connection, sorted(set(concepts))).items():
        for statement in statements:
            match statement:
                case ConceptDeclaration(definition=definition):
                    definitions.setdefault(key, definition)
                case _:
                    pass
    return definitions


def affected_keys(connection: Connection, keys: Iterable[str]) -> list[str]:
    """The keys, and each dataset or field that stores one of the concepts among them, whose text names it."""
    concepts = sorted({key for key in keys if key.startswith("concept:")})
    return sorted({*keys, *connection.scalars(storing_assets_select(concepts))})


def database_stamp(connection: Connection) -> Stamp:
    claims, verdicts, readings, newest = connection.execute(stamp_select()).one()
    return Stamp(claims=claims, verdicts=verdicts, readings=readings, newest=newest)


@dataclass(frozen=True)
class Snapshot:
    """The entries of things, the keys that have no entry any more, and the stamp of the records they came from."""

    entries: tuple[SearchEntry, ...]
    gone: tuple[str, ...]
    stamp: Stamp


def read_snapshot(connection: Connection, keys: Iterable[str] | None) -> Snapshot:
    """The entries of the keys and of the things whose text names them, or of every declared thing."""
    wanted = None if keys is None else affected_keys(connection, keys)
    things = dict(connection.execute(things_select(wanted)).all())
    about = statements_about(connection, sorted(things))
    stored = {concept for key in things for concept, _ in own_texts(key, about.get(key, ())).stored}
    definitions = concept_definitions(connection, stored)

    def entry(key: str, kind: str) -> SearchEntry:
        ref = parse_key(key)
        return SearchEntry(
            key=key, kind=ThingKind(kind), system=system_of(ref), text=entry_text(ref, about.get(key, ()), definitions)
        )

    return Snapshot(
        entries=tuple(entry(key, kind) for key, kind in things.items()),
        gone=tuple(key for key in wanted or () if key not in things),
        stamp=database_stamp(connection),
    )


class ThingIndex:
    """
    Keeps a search index of things in step with the database. A wait longer than `wait` raises TimeoutError, and
    the work goes on in the background. Made on the server's event loop.
    """

    def __init__(self, port: ThingSearch, reader: Engine, wait: timedelta) -> None:
        self.port = port
        self.reader = reader
        self.wait = wait
        self.lock = asyncio.Lock()
        self.running: set[asyncio.Task[object]] = set()
        self.loop = asyncio.get_running_loop()

    def snapshot(self, keys: Iterable[str] | None) -> Snapshot:
        with self.reader.begin() as connection:
            return read_snapshot(connection, keys)

    def stamp(self) -> Stamp:
        with self.reader.begin() as connection:
            return database_stamp(connection)

    async def rebuild(self) -> None:
        """The caller holds the lock."""
        snapshot = await asyncio.to_thread(self.snapshot, None)
        await self.port.clear()
        await self.port.replace(snapshot.entries)
        await self.port.write_stamp(snapshot.stamp.text)

    async def refresh(self, before: Stamp, keys: frozenset[str]) -> None:
        """Rebuild the entries of the keys, or all, if the index was not built from the records before."""
        async with self.lock:
            if await self.port.read_stamp() != before.text:
                await self.rebuild()
                return
            snapshot = await asyncio.to_thread(self.snapshot, keys)
            await self.port.remove(snapshot.gone)
            await self.port.replace(snapshot.entries)
            await self.port.write_stamp(snapshot.stamp.text)

    async def update(self, before: Stamp, keys: frozenset[str]) -> None:
        """After a build transaction: `before` is the stamp before it, `keys` the keys it touched. Never raises."""
        try:
            await self.bounded(self.refresh(before, keys))
        except Exception:
            logging.getLogger(__name__).warning("The search index of things was not updated.", exc_info=True)

    def update_from_thread(self, before: Stamp, keys: frozenset[str]) -> None:
        """`update` from a worker thread of a synchronous tool."""
        asyncio.run_coroutine_threadsafe(self.update(before, keys), self.loop).result()

    async def search(self, queries: Sequence[str], kinds: Sequence[ThingKind], limit: int) -> list[str]:
        """Rebuild the index first if it was not built from the current records."""

        async def current() -> list[str]:
            async with self.lock:
                stamp = await asyncio.to_thread(self.stamp)
                if await self.port.read_stamp() != stamp.text:
                    await self.rebuild()
            return await self.port.search(queries, kinds, limit)

        return await self.bounded(current())

    async def bounded[T](self, work: Coroutine[object, object, T]) -> T:
        task = asyncio.create_task(work)
        self.running.add(task)
        task.add_done_callback(self.finished)
        return await asyncio.wait_for(asyncio.shield(task), self.wait.total_seconds())

    def finished(self, task: asyncio.Task[object]) -> None:
        self.running.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logging.getLogger(__name__).warning("Work on the search index of things failed.", exc_info=task.exception())

    async def aclose(self) -> None:
        for task in self.running:
            task.cancel()
        await asyncio.gather(*self.running, return_exceptions=True)
        await self.port.aclose()


def query_texts(text: str) -> list[str]:
    """The whole text, then each distinct word of it with 3 or more letters, so that each is searched apart."""
    words = [word for word in re.findall(r"[^\W_]+", text.casefold()) if len(word) >= 3]
    return list(dict.fromkeys([text, *words]))


def spaced(text: str) -> str:
    """Lower case, with `_` and `-` as spaces, as find_things compares names."""
    return text.lower().replace("_", " ").replace("-", " ")


def of_kinds(keys: Iterable[str], kinds: Sequence[ThingKind]) -> list[str]:
    return [key for key in keys if not kinds or key.split(":", 1)[0] in kinds]


@dataclass(frozen=True)
class FoundKeys:
    """Keys whose names or descriptions hold the text, and keys by meaning, best first."""

    substring: tuple[str, ...]
    meaning: tuple[str, ...]
    available: bool


def find_order(found: FoundKeys) -> list[tuple[str, bool]]:
    """
    Each key once with whether it was found by meaning: the substring matches in key order, then the matches by
    meaning, concepts first, in rank order otherwise.
    """
    by_meaning = sorted(
        (key for key in dict.fromkeys(found.meaning) if key not in found.substring),
        key=lambda key: not key.startswith("concept:"),
    )
    return [*((key, False) for key in found.substring), *((key, True) for key in by_meaning)]


def reason(key: str, statements: Iterable[AnyStatement], text: str, *, by_meaning: bool) -> str:
    """
    A short reason, from the atlas, why a thing matches: `name`, `also named <name>`, `stores <concept> (<match>)`
    or the start of a description.
    """
    own = own_texts(key, statements)
    name = name_of(parse_key(key))

    def short(description: str) -> str:
        return one_line(description)[:80]

    if not by_meaning:
        wanted = spaced(text)
        if wanted in spaced(name):
            return "name"
        given = [given for given in own.names if wanted in spaced(given)]
        described = [short(description) for description in own.descriptions if wanted in spaced(description)]
        return next(iter([*(f"also named {given}" for given in given), *described]), "name")
    words = set(query_texts(text)[1:]) or {text.casefold()}

    def shares(name: str) -> bool:
        return bool(words & set(name_words(name)))

    candidates = [
        *(["name"] if shares(name) else []),
        *(f"also named {given}" for given in own.names if shares(given)),
        *(f"stores {concept} ({match})" for concept, match in own.stored if shares(name_of(parse_key(concept)))),
        *(short(description) for description in own.descriptions),
        *(f"stores {concept} ({match})" for concept, match in own.stored),
    ]
    return next(iter(candidates), "name")


def substring_keys(reader: Engine, text: str, kinds: Sequence[ThingKind]) -> list[str]:
    with reader.begin() as connection:
        return of_kinds(find_things(connection, text), kinds)


async def find_keys(
    reader: Engine, index: ThingIndex | None, text: str, kinds: Sequence[ThingKind], limit: int
) -> FoundKeys:
    """
    The substring matches of the whole text, and the matches by meaning of the text and its words. Without an
    index, or when it fails or does not answer in time, the matches by meaning are empty and not available.
    """
    substring = tuple(await asyncio.to_thread(substring_keys, reader, text, kinds))
    if index is None:
        return FoundKeys(substring=substring, meaning=(), available=False)
    try:
        meaning = await index.search(query_texts(text), kinds, limit)
    except Exception:
        logging.getLogger(__name__).warning("Search by meaning failed.", exc_info=True)
        return FoundKeys(substring=substring, meaning=(), available=False)
    return FoundKeys(substring=substring, meaning=tuple(of_kinds(meaning, kinds)), available=True)
