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

from agent_skills_mcp.atlas.base import OtherName, name_form
from agent_skills_mcp.atlas.claims import Claim, Found, UnrecognizedClaim, stored_claim
from agent_skills_mcp.atlas.index import find_things
from agent_skills_mcp.atlas.queries.search import (
    build_claims_in_force_select,
    build_stamp_select,
    build_storing_assets_select,
    build_things_select,
)
from agent_skills_mcp.atlas.refs import (
    AnyRef,
    CategoryRef,
    ClassificationRef,
    CodebaseRef,
    ConceptRef,
    DatasetRef,
    FieldRef,
    GlossaryRef,
    NamespaceRef,
    OpenRef,
    PartRef,
    PersonRef,
    ProcessRef,
    RuleRef,
    SystemRef,
    escaped_kind,
    key_of,
    kind_name,
    name_of,
    stored_ref,
)
from agent_skills_mcp.atlas.render import one_line
from agent_skills_mcp.atlas.statements import (
    Abbreviation,
    Access,
    AnyStatement,
    Authority,
    CategoryDeclaration,
    ClassificationAssignment,
    ClassificationDeclaration,
    CodebaseDeclaration,
    ConceptCategory,
    ConceptDeclaration,
    ConceptGlossary,
    ConceptRelation,
    DatasetDeclaration,
    DatasetIndex,
    Derivation,
    Description,
    FieldDeclaration,
    ForeignKey,
    Formula,
    Gap,
    GlossaryDeclaration,
    KindOfSystem,
    Match,
    Meaning,
    Name,
    NamespaceDeclaration,
    OpenDeclaration,
    OpenFieldValue,
    OpenRelation,
    Owner,
    PartDeclaration,
    PersonDeclaration,
    PersonRole,
    PrimaryKey,
    ProcessDeclaration,
    Relationship,
    RuleDeclaration,
    RuleScope,
    SameAs,
    SystemDeclaration,
    Usage,
)


class ThingKind(StrEnum):
    system = "system"
    codebase = "codebase"
    namespace = "namespace"
    dataset = "dataset"
    field = "field"
    process = "process"
    concept = "concept"
    rule = "rule"
    glossary = "glossary"
    category = "category"
    classification = "classification"


type SearchKind = ThingKind | OtherName
"""A known kind of thing that the search holds, or the kind name of an open element."""


def search_kind(written: str) -> SearchKind:
    """The kind that a filter names: a known kind of thing, else the kind name of an open element, in its form."""
    form = name_form(written)
    return next((kind for kind in ThingKind if kind.value == form), OtherName(form))


def hash_entry_id(key: str) -> str:
    """Hash id the search index accepts."""
    return f"t-{hashlib.sha256(key.encode()).hexdigest()[:16]}"


@dataclass(frozen=True)
class SearchEntry:
    """What the search index holds of one thing."""

    key: str
    kind: SearchKind
    system: str | None
    text: str


@dataclass(frozen=True)
class Stamp:
    """Records the index was built from."""

    claims: int
    verdicts: int
    readings: int
    newest: str | None

    @property
    def text(self) -> str:
        return f"{self.claims} claims, {self.verdicts} verdicts, {self.readings} readings, newest {self.newest}"


def build_paused_stamp() -> str:
    """Stamp while a build runs."""
    return "paused while a build runs"


@dataclass(frozen=True)
class Matches:
    keys: list[str]
    behind: bool
    """The index waits for a build to end."""


class ThingSearch(Protocol):
    """Search by meaning. Cache of the database."""

    async def replace(self, entries: Sequence[SearchEntry]) -> None: ...

    async def remove(self, keys: Sequence[str]) -> None: ...

    async def clear(self) -> None:
        """Remove every entry and the stamp."""
        ...

    async def search(self, queries: Sequence[str], kinds: Sequence[SearchKind], limit: int) -> list[str]:
        """No kinds: every kind."""
        ...

    async def read_stamp(self) -> str | None: ...

    async def write_stamp(self, stamp: str) -> None: ...

    async def aclose(self) -> None: ...


def split_name_words(name: str) -> list[str]:
    """Split at `_`, `-`, `/`, space, camel case."""
    space_text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)
    return [word.lower() for word in re.split(r"[\s_/-]+", space_text) if word]


def list_own_names(ref: AnyRef) -> tuple[str, ...]:
    """Names below the home."""
    match ref:
        case NamespaceRef() | DatasetRef() | ProcessRef():
            return ref.path
        case FieldRef():
            return (*ref.path, ref.field)
        case (
            SystemRef()
            | CodebaseRef()
            | PartRef()
            | ConceptRef()
            | RuleRef()
            | GlossaryRef()
            | CategoryRef()
            | ClassificationRef()
            | PersonRef()
            | OpenRef()
        ):
            return (name_of(ref),)
        case _:
            assert_never(ref)


def find_system(ref: AnyRef) -> str | None:
    match ref:
        case SystemRef() | NamespaceRef() | DatasetRef() | FieldRef():
            return ref.system
        case ProcessRef(home=SystemRef(system=system)):
            return system
        case (
            ProcessRef()
            | CodebaseRef()
            | PartRef()
            | ConceptRef()
            | RuleRef()
            | GlossaryRef()
            | CategoryRef()
            | ClassificationRef()
            | PersonRef()
            | OpenRef()
        ):
            return None
        case _:
            assert_never(ref)


@dataclass(frozen=True)
class OwnTexts:
    names: tuple[str, ...]
    descriptions: tuple[str, ...]
    details: tuple[str, ...]
    stored: tuple[tuple[str, Match], ...]


def collect_own_texts(key: str, statements: Iterable[AnyStatement]) -> OwnTexts:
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
            case ConceptDeclaration(ref=ref, definition=definition, name=name) if key_of(ref) == key:
                descriptions.extend(() if definition is None else (definition,))
                names.extend(() if name is None else (name,))
            case RuleDeclaration(ref=ref, description=description, expression=expression, name=name) if (
                key_of(ref) == key
            ):
                descriptions.append(description)
                names.extend(() if name is None else (name,))
                details.extend(() if expression is None else (expression,))
            case SystemDeclaration(ref=ref, name=str() as name) | CodebaseDeclaration(ref=ref, name=str() as name) if (
                key_of(ref) == key
            ):
                names.append(name)
            case FieldDeclaration(ref=ref, data_type=data_type) if key_of(ref) == key:
                details.extend(() if data_type is None else (data_type,))
            case GlossaryDeclaration(ref=ref, name=name) | CategoryDeclaration(ref=ref, name=name) if (
                key_of(ref) == key
            ):
                names.append(name)
            case ClassificationDeclaration(ref=ref, name=name, description=description) if key_of(ref) == key:
                names.append(name)
                descriptions.append(description)
            case PersonDeclaration(ref=ref, name=name) | OpenDeclaration(ref=ref, name=name) if key_of(ref) == key:
                names.append(name)
            case PersonRole(subject=subject, role=role) if key_of(subject) == key:
                details.append(role)
            case Abbreviation(concept=concept, text=text) if key_of(concept) == key:
                names.append(text)
            case Owner(subject=subject, text=text) if key_of(subject) == key:
                details.append(text)
            case KindOfSystem(subject=subject, system_kind=system_kind, product=product) if key_of(subject) == key:
                details.extend((system_kind.value.replace("_", " "), *(() if product is None else (product,))))
            case Usage(concept=concept, text=text) if key_of(concept) == key:
                details.append(text)
            case Formula(concept=concept, expression=expression) if key_of(concept) == key:
                details.append(expression)
            case Meaning(asset=asset, concept=concept, match=match) if key_of(asset) == key:
                stored.append((key_of(concept), match))
            case OpenFieldValue(element=element, field_name=field, value=value) if key_of(element) == key:
                details.append(f"{field.replace('_', ' ')} {value}")
            case (
                SystemDeclaration()
                | CodebaseDeclaration()
                | NamespaceDeclaration()
                | DatasetDeclaration()
                | ProcessDeclaration()
                | FieldDeclaration()
                | ConceptDeclaration()
                | RuleDeclaration()
                | GlossaryDeclaration()
                | CategoryDeclaration()
                | ClassificationDeclaration()
                | Name()
                | Description()
                | Derivation()
                | Access()
                | Meaning()
                | ConceptRelation()
                | ConceptGlossary()
                | ConceptCategory()
                | Abbreviation()
                | Usage()
                | KindOfSystem()
                | Owner()
                | PersonDeclaration()
                | PartDeclaration()
                | PersonRole()
                | Authority()
                | PrimaryKey()
                | ForeignKey()
                | DatasetIndex()
                | ClassificationAssignment()
                | Relationship()
                | RuleScope()
                | Formula()
                | Gap()
                | OpenDeclaration()
                | OpenFieldValue()
                | OpenRelation()
                | SameAs()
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


def write_entry_text(ref: AnyRef, statements: Iterable[AnyStatement], definitions: Mapping[str, str]) -> str:
    """Claims in force only. Field gets stored concept definitions."""
    own = collect_own_texts(key_of(ref), statements)

    def list_concept_parts(concept: str) -> list[str]:
        words = " ".join(split_name_words(name_of(stored_ref(concept))))
        match ref:
            case FieldRef():
                return [words, *([definitions[concept]] if concept in definitions else [])]
            case DatasetRef():
                return [words]
            case (
                SystemRef()
                | CodebaseRef()
                | PartRef()
                | NamespaceRef()
                | ProcessRef()
                | ConceptRef()
                | RuleRef()
                | GlossaryRef()
                | CategoryRef()
                | ClassificationRef()
                | PersonRef()
                | OpenRef()
            ):
                return []
            case _:
                assert_never(ref)

    parts = [
        kind_name(ref).replace("_", " "),
        " ".join(word for name in list_own_names(ref) for word in split_name_words(name)),
        *own.names,
        *own.descriptions,
        *own.details,
        *(part for concept, _ in own.stored for part in list_concept_parts(concept)),
    ]
    return ". ".join(dict.fromkeys(one_line(part).rstrip(".") for part in parts if part.strip(" .")))


def read_statements_about(connection: Connection, keys: Sequence[str] | None) -> dict[str, list[AnyStatement]]:
    """No keys, every thing. Oldest first. A claim that this code does not recognize adds no text."""
    about: defaultdict[str, list[AnyStatement]] = defaultdict(list)
    for key, claim_id, kind, record, state in connection.execute(build_claims_in_force_select(keys)):
        match stored_claim(claim_id, kind, record, state):
            case Found(claim=Claim(statement=statement)):
                about[key].append(statement)
            case UnrecognizedClaim():
                pass
            case _ as unreachable:
                assert_never(unreachable)
    return about


def read_concept_definitions(connection: Connection, concepts: Iterable[str]) -> dict[str, str]:
    """Oldest declaration with a definition wins. A concept without one is left out."""
    definitions: dict[str, str] = {}
    for key, statements in read_statements_about(connection, sorted(set(concepts))).items():
        for statement in statements:
            match statement:
                case ConceptDeclaration(definition=str() as definition):
                    definitions.setdefault(key, definition)
                case _:
                    pass
    return definitions


def find_affected_keys(connection: Connection, keys: Iterable[str]) -> list[str]:
    """Keys and assets whose text names them."""
    concepts = sorted({key for key in keys if key.startswith("concept:")})
    return sorted({*keys, *connection.scalars(build_storing_assets_select(concepts))})


def read_database_stamp(connection: Connection) -> Stamp:
    claims, verdicts, readings, newest = connection.execute(build_stamp_select()).one()
    return Stamp(claims=claims, verdicts=verdicts, readings=readings, newest=newest)


@dataclass(frozen=True)
class Snapshot:
    entries: tuple[SearchEntry, ...]
    gone: tuple[str, ...]
    stamp: Stamp


def read_snapshot(connection: Connection, keys: Iterable[str] | None) -> Snapshot:
    """
    No keys, every thing. An open element gets an entry by the kind name of its key. A thing row of a key that
    this code does not parse, or of a kind that the search does not hold, such as a person, gets no entry.
    """
    wanted = None if keys is None else find_affected_keys(connection, keys)
    things = dict(connection.execute(build_things_select(wanted)).all())
    about = read_statements_about(connection, sorted(things))
    stored = {concept for key in things for concept, _ in collect_own_texts(key, about.get(key, ())).stored}
    definitions = read_concept_definitions(connection, stored)
    kinds = {kind.value: kind for kind in ThingKind}
    entries: list[SearchEntry] = []
    for key, kind in things.items():
        try:
            ref = stored_ref(key)
        except ValueError:
            continue
        match ref:
            case OpenRef():
                searched: SearchKind | None = OtherName(ref.element_kind)
            case _:
                searched = kinds.get(kind)
        if searched is not None:
            entries.append(
                SearchEntry(
                    key=key,
                    kind=searched,
                    system=find_system(ref),
                    text=write_entry_text(ref, about.get(key, ()), definitions),
                )
            )
    return Snapshot(
        entries=tuple(entries),
        gone=tuple(key for key in wanted or () if key not in things),
        stamp=read_database_stamp(connection),
    )


class ThingIndex:
    """Search index kept in step with the database. Past `wait`, raise TimeoutError and keep working."""

    def __init__(self, port: ThingSearch, reader: Engine, wait: timedelta) -> None:
        self.port = port
        self.reader = reader
        self.wait = wait
        self.lock = asyncio.Lock()
        self.running: set[asyncio.Task[object]] = set()
        self.loop = asyncio.get_running_loop()

    def take_snapshot(self, keys: Iterable[str] | None) -> Snapshot:
        with self.reader.begin() as connection:
            return read_snapshot(connection, keys)

    def compute_stamp(self) -> Stamp:
        with self.reader.begin() as connection:
            return read_database_stamp(connection)

    async def rebuild(self) -> None:
        """The caller holds the lock."""
        snapshot = await asyncio.to_thread(self.take_snapshot, None)
        await self.port.clear()
        await self.port.replace(snapshot.entries)
        await self.port.write_stamp(snapshot.stamp.text)

    async def refresh(self, before: Stamp, keys: frozenset[str]) -> None:
        """Rebuild if stale."""
        async with self.lock:
            if await self.port.read_stamp() != before.text:
                await self.rebuild()
                return
            snapshot = await asyncio.to_thread(self.take_snapshot, keys)
            await self.port.remove(snapshot.gone)
            await self.port.replace(snapshot.entries)
            await self.port.write_stamp(snapshot.stamp.text)

    async def update(self, before: Stamp, keys: frozenset[str]) -> None:
        """Never raises."""
        try:
            await self.run_bounded(self.refresh(before, keys))
        except Exception:
            logging.getLogger(__name__).warning("The search index of things was not updated.", exc_info=True)

    def update_from_thread(self, before: Stamp, keys: frozenset[str]) -> None:
        asyncio.run_coroutine_threadsafe(self.update(before, keys), self.loop).result()

    async def pause(self) -> None:
        """Never raises. Lookups search the index as it is."""

        async def write_paused() -> None:
            async with self.lock:
                await self.port.write_stamp(build_paused_stamp())

        try:
            await self.run_bounded(write_paused())
        except Exception:
            logging.getLogger(__name__).warning("The search index of things was not paused.", exc_info=True)

    def pause_from_thread(self) -> None:
        asyncio.run_coroutine_threadsafe(self.pause(), self.loop).result()

    async def rebuild_locked(self) -> None:
        async with self.lock:
            await self.rebuild()

    async def start_rebuild(self) -> None:
        """Does not wait for the rebuild."""
        task = asyncio.create_task(self.rebuild_locked())
        self.running.add(task)
        task.add_done_callback(self.forget_finished)

    def start_rebuild_from_thread(self) -> None:
        asyncio.run_coroutine_threadsafe(self.start_rebuild(), self.loop).result()

    async def search(self, queries: Sequence[str], kinds: Sequence[SearchKind], limit: int) -> Matches:
        """Rebuild first if stale, unless paused."""

        async def search_current() -> Matches:
            async with self.lock:
                stored = await self.port.read_stamp()
                behind = stored == build_paused_stamp()
                if not behind and stored != (await asyncio.to_thread(self.compute_stamp)).text:
                    await self.rebuild()
            return Matches(await self.port.search(queries, kinds, limit), behind)

        return await self.run_bounded(search_current())

    async def run_bounded[T](self, work: Coroutine[object, object, T]) -> T:
        task = asyncio.create_task(work)
        self.running.add(task)
        task.add_done_callback(self.forget_finished)
        return await asyncio.wait_for(asyncio.shield(task), self.wait.total_seconds())

    def forget_finished(self, task: asyncio.Task[object]) -> None:
        self.running.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logging.getLogger(__name__).warning("Work on the search index of things failed.", exc_info=task.exception())

    async def aclose(self) -> None:
        for task in self.running:
            task.cancel()
        await asyncio.gather(*self.running, return_exceptions=True)
        await self.port.aclose()


def list_keywords(text: str, min_letters: int = 3) -> list[str]:
    """Distinct lower-case words, short ones dropped."""
    words = (word for word in re.findall(r"[^\W_]+", text.casefold()) if len(word) >= min_letters)
    return list(dict.fromkeys(words))


def build_query_texts(text: str) -> list[str]:
    """Whole text, then each keyword."""
    return list(dict.fromkeys([text, *list_keywords(text)]))


def space_text(text: str) -> str:
    """As find_things compares names."""
    return text.lower().replace("_", " ").replace("-", " ")


def filter_kinds(keys: Iterable[str], kinds: Sequence[SearchKind]) -> list[str]:
    starts = {escaped_kind(kind.value) for kind in kinds}
    return [key for key in keys if not kinds or key.split(":", 1)[0] in starts]


@dataclass(frozen=True)
class FoundKeys:
    substring: tuple[str, ...]
    meaning: tuple[str, ...]
    available: bool
    behind: bool


def find_order(found: FoundKeys) -> list[tuple[str, bool]]:
    """Substring matches, then meaning matches, concepts first."""
    by_meaning = sorted(
        (key for key in dict.fromkeys(found.meaning) if key not in found.substring),
        key=lambda key: not key.startswith("concept:"),
    )
    return [*((key, False) for key in found.substring), *((key, True) for key in by_meaning)]


def explain_match(key: str, statements: Iterable[AnyStatement], text: str, *, by_meaning: bool) -> str:
    own = collect_own_texts(key, statements)
    ref = stored_ref(key)
    name = name_of(ref)

    def shorten(description: str) -> str:
        return one_line(description)[:80]

    if not by_meaning:
        wanted = space_text(text)
        if wanted in space_text(name):
            return "name"
        given = [given for given in own.names if wanted in space_text(given)]
        described = [shorten(description) for description in own.descriptions if wanted in space_text(description)]
        kind = [f"kind {kind_name(ref)}"] if wanted in space_text(kind_name(ref)) else []
        return next(iter([*(f"also named {given}" for given in given), *described, *kind]), "name")
    words = set(build_query_texts(text)[1:]) or {text.casefold()}

    def shares_word(name: str) -> bool:
        return bool(words & set(split_name_words(name)))

    candidates = [
        *(["name"] if shares_word(name) else []),
        *(f"also named {given}" for given in own.names if shares_word(given)),
        *(f"stores {concept} ({match})" for concept, match in own.stored if shares_word(name_of(stored_ref(concept)))),
        *(shorten(description) for description in own.descriptions),
        *(f"stores {concept} ({match})" for concept, match in own.stored),
    ]
    return next(iter(candidates), "name")


def find_substring_keys(reader: Engine, text: str, kinds: Sequence[SearchKind]) -> list[str]:
    with reader.begin() as connection:
        return filter_kinds(find_things(connection, text), kinds)


async def find_keys(
    reader: Engine, index: ThingIndex | None, text: str, kinds: Sequence[SearchKind], limit: int
) -> FoundKeys:
    """Index missing, failed or slow: no meaning matches."""
    substring = tuple(await asyncio.to_thread(find_substring_keys, reader, text, kinds))
    if index is None:
        return FoundKeys(substring=substring, meaning=(), available=False, behind=False)
    try:
        matches = await index.search(build_query_texts(text), kinds, limit)
    except Exception:
        logging.getLogger(__name__).warning("Search by meaning failed.", exc_info=True)
        return FoundKeys(substring=substring, meaning=(), available=False, behind=False)
    return FoundKeys(
        substring=substring,
        meaning=tuple(filter_kinds(matches.keys, kinds)),
        available=True,
        behind=matches.behind,
    )
