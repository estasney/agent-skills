import json
import math
import os
import re
import sqlite3
import time
import unicodedata
import uuid
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal, TypedDict
from urllib.parse import unquote, urlparse

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

EntityId = Annotated[str, StringConstraints(pattern=r"^[PQ][1-9][0-9]*$")]
ItemId = Annotated[str, StringConstraints(pattern=r"^Q[1-9][0-9]*$")]


def normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def boundary(previous: str, current: str, following: str) -> bool:
    return current.isupper() and (
        previous.islower() or previous.isdigit() or (previous.isupper() and following.islower())
    )


def words(name: str) -> list[str]:
    parts: list[str] = []
    for run in re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", name)):
        cuts = [
            index for index in range(1, len(run)) if boundary(run[index - 1], run[index], run[index + 1 : index + 2])
        ]
        parts += [run[start:end] for start, end in zip([0, *cuts], [*cuts, len(run)], strict=True)]
    return [found for part in parts if (found := normalized(part))]


def spelled(name: str) -> str:
    return " ".join(words(name)) or normalized(name)


def grams(key: str) -> set[str]:
    padded = [f"  {word} " for word in re.findall(r"[^\W_]+", key)]
    return {word[at : at + 3] for word in padded for at in range(len(word) - 2)}


def not_blank(text: str) -> str:
    if not normalized(text):
        raise ValueError("it must have a character that is not white space")
    return text


Text = Annotated[str, AfterValidator(not_blank)]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Start(StrEnum):
    INSTANCE_OF = "P1"
    SUBCLASS_OF = "P2"
    PART_OF = "P3"
    PATH = "P4"
    CONTENT_HASH = "P5"
    LOCATION = "P6"
    INVENTORY_REASON = "P7"
    FILE = "Q1"
    DIRECTORY = "Q2"


def starting() -> list[tuple[Start, str]]:
    return [
        (Start.INSTANCE_OF, "instance of"),
        (Start.SUBCLASS_OF, "subclass of"),
        (Start.PART_OF, "part of"),
        (Start.PATH, "path"),
        (Start.CONTENT_HASH, "content hash"),
        (Start.LOCATION, "location"),
        (Start.INVENTORY_REASON, "inventory reason"),
        (Start.FILE, "file"),
        (Start.DIRECTORY, "directory"),
    ]


class Agent(Closed):
    kind: Literal["Person", "SoftwareAgent"]
    name: Annotated[str, StringConstraints(min_length=1)]


def server_agent() -> Agent:
    return Agent(kind="SoftwareAgent", name="data-atlas")


def worker_agent() -> Agent:
    return Agent(kind="SoftwareAgent", name="model")


class EntityValue(Closed):
    type: Literal["entity"] = "entity"
    id: EntityId


class StringValue(Closed):
    type: Literal["string"] = "string"
    value: str


class DecimalValue(Closed):
    type: Literal["decimal"] = "decimal"
    value: Annotated[Decimal, Field(allow_inf_nan=False)]


class DateTimeValue(Closed):
    type: Literal["dateTime"] = "dateTime"
    value: AwareDatetime


Value = Annotated[EntityValue | StringValue | DecimalValue | DateTimeValue, Field(discriminator="type")]


class Claim(Closed):
    property: EntityId
    value: Value
    references: Annotated[frozenset[str], Field(min_length=1)]


class Statement(Closed):
    id: str
    subject: EntityId
    property: EntityId
    value: Value
    references: frozenset[str]


class Body(Closed):
    label: str | None = None
    set_label: bool = False
    description: str | None = None
    set_description: bool = False
    aliases_added: list[str] = []
    aliases_removed: list[str] = []
    redirect: EntityId | None = None
    added: list[Statement] = []
    removed: list[str] = []
    mentions_added: list[int] = []
    mentions_removed: list[int] = []


class Change(Closed):
    number: int
    entity: EntityId
    seq: int
    agent: Agent
    at: AwareDatetime
    body: Body


class Create(Closed):
    kind: Literal["create"] = "create"
    prefix: Literal["P", "Q"] = "Q"
    label: str | None = None
    description: Text | None = None
    aliases: list[Text] = []
    claims: list[Claim] = []
    mentions: list[int] = []


class Terms(Closed):
    kind: Literal["terms"] = "terms"
    entity: EntityId
    label: Text | None = None
    description: Text | None = None
    add_aliases: list[Text] = []
    remove_aliases: list[str] = []


class Merge(Closed):
    kind: Literal["merge"] = "merge"
    entities: Annotated[frozenset[ItemId], Field(min_length=2, max_length=2)]


class Update(Closed):
    kind: Literal["update"] = "update"
    entity: EntityId
    add: list[Claim] = []
    remove: list[str] = []


class Remove(Closed):
    kind: Literal["remove"] = "remove"
    entity: EntityId


class Mentions(Closed):
    kind: Literal["mentions"] = "mentions"
    entity: EntityId
    add: list[int] = []
    remove: list[int] = []
    add_aliases: list[Text] = []


type Edits = Create | Update | Remove | Terms | Merge | Mentions
Edit = Annotated[Create | Update | Remove | Terms | Merge | Mentions, Field(discriminator="kind")]


class Ref(Closed):
    id: EntityId
    removed: bool


class Reference(Closed):
    id: str
    agent: Agent
    material: str


class Read(Closed):
    id: str
    property: Ref
    value: Ref | StringValue | DecimalValue | DateTimeValue
    references: list[str]


class Entity(Closed):
    id: EntityId
    label: str | None
    removed: bool
    statements: list[Read]


class Step(Closed):
    seq: int
    at: AwareDatetime
    agent: Agent
    label: str | None
    description: str | None
    statements: list[Statement]


class Scoped(Closed):
    scope: EntityId
    statements: list[Read]


class BadSetting(LookupError):
    def __init__(self, value: str | None, reason: str) -> None:
        self.value = value
        super().__init__(reason)


class ForeignDatabase(BadSetting):
    pass


class BadLimit(ValueError):
    def __init__(self, name: str, value: str, reason: str, accepted: str = "a number above 0") -> None:
        self.name = name
        self.value = value
        self.accepted = accepted
        super().__init__(reason)


class EmptyEntity(ValueError):
    pass


class UnknownEntity(KeyError):
    pass


class UnknownStatement(KeyError):
    pass


class UnknownReference(KeyError):
    pass


class UnknownAlias(KeyError):
    pass


class Duplicate(ValueError):
    def __init__(self, entity: EntityId, label: str, description: str) -> None:
        super().__init__(f"{entity} already has this label and description")
        self.entity = entity
        self.label = label
        self.description = description


class Redirected(KeyError):
    def __init__(self, entity: EntityId, target: EntityId) -> None:
        super().__init__(f"{entity} was merged into {target}")
        self.entity = entity
        self.target = target


class BuiltIn(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(f"{entity} is a built-in class or property; it cannot be matched, merged or edited")
        self.entity = entity


class Inventoried(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(
            f"{entity} is a file or directory in the inventory and cannot be merged; a merge says two entities "
            "are the same thing, and a thing defined in a file is linked to it in a later epic"
        )
        self.entity = entity


class PathNamed(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(
            f"{entity} is a file or directory in the inventory; its label is its path, so its label and "
            "description cannot be edited"
        )
        self.entity = entity


class RemovedEntity(ValueError):
    def __init__(self, entity: EntityId) -> None:
        super().__init__(f"{entity} is removed; it has no label or description")
        self.entity = entity


class Candidate(Closed):
    id: EntityId
    label: str | None
    description: str | None


class Hit(Closed):
    id: EntityId
    label: str | None
    description: str | None
    match: str


def schema() -> str:
    return """
    CREATE TABLE IF NOT EXISTS setting (name TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT;
    CREATE TABLE IF NOT EXISTS counter (prefix TEXT PRIMARY KEY, last INTEGER NOT NULL) STRICT;
    CREATE TABLE IF NOT EXISTS entity (id TEXT PRIMARY KEY) STRICT;
    CREATE TABLE IF NOT EXISTS reference (
        id TEXT PRIMARY KEY,
        agent TEXT NOT NULL,
        material TEXT NOT NULL,
        UNIQUE (agent, material)
    ) STRICT;
    CREATE TABLE IF NOT EXISTS change (
        number INTEGER PRIMARY KEY AUTOINCREMENT,
        entity TEXT NOT NULL REFERENCES entity (id),
        seq INTEGER NOT NULL,
        agent TEXT NOT NULL,
        at TEXT NOT NULL,
        body TEXT NOT NULL,
        UNIQUE (entity, seq)
    ) STRICT;
    CREATE TRIGGER IF NOT EXISTS change_kept BEFORE UPDATE ON change BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END;
    CREATE TRIGGER IF NOT EXISTS change_never_removed BEFORE DELETE ON change
        BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END;
    CREATE TRIGGER IF NOT EXISTS reference_kept BEFORE UPDATE ON reference
        BEGIN SELECT RAISE(ABORT, 'references are append-only'); END;
    CREATE TRIGGER IF NOT EXISTS reference_never_removed BEFORE DELETE ON reference
        BEGIN SELECT RAISE(ABORT, 'references are append-only'); END;
    CREATE TABLE IF NOT EXISTS label (entity TEXT PRIMARY KEY, label TEXT NOT NULL) STRICT;
    CREATE TABLE IF NOT EXISTS current (
        statement TEXT PRIMARY KEY,
        subject TEXT NOT NULL,
        property TEXT NOT NULL,
        value_type TEXT NOT NULL,
        value TEXT NOT NULL
    ) STRICT;
    CREATE INDEX IF NOT EXISTS current_subject ON current (subject, property);
    CREATE INDEX IF NOT EXISTS current_value ON current (property, value_type, value);
    CREATE TABLE IF NOT EXISTS current_reference (
        statement TEXT NOT NULL,
        reference TEXT NOT NULL,
        PRIMARY KEY (statement, reference)
    ) STRICT;
    CREATE TABLE IF NOT EXISTS label_history (
        entity TEXT NOT NULL,
        label TEXT,
        from_seq INTEGER NOT NULL,
        to_seq INTEGER,
        PRIMARY KEY (entity, from_seq)
    ) STRICT;
    CREATE TABLE IF NOT EXISTS history (
        statement TEXT PRIMARY KEY,
        body TEXT NOT NULL,
        subject TEXT NOT NULL,
        from_seq INTEGER NOT NULL,
        to_seq INTEGER
    ) STRICT;
    CREATE INDEX IF NOT EXISTS history_subject ON history (subject, from_seq);
    CREATE TABLE IF NOT EXISTS description (entity TEXT PRIMARY KEY, description TEXT NOT NULL, key TEXT NOT NULL) STRICT;
    CREATE INDEX IF NOT EXISTS description_key ON description (key);
    CREATE TABLE IF NOT EXISTS description_history (
        entity TEXT NOT NULL,
        description TEXT,
        from_seq INTEGER NOT NULL,
        to_seq INTEGER,
        PRIMARY KEY (entity, from_seq)
    ) STRICT;
    CREATE TABLE IF NOT EXISTS alias (entity TEXT NOT NULL, alias TEXT NOT NULL, PRIMARY KEY (entity, alias)) STRICT;
    CREATE TABLE IF NOT EXISTS redirect (entity TEXT PRIMARY KEY, target TEXT NOT NULL) STRICT;
    CREATE TABLE IF NOT EXISTS entity_mention (annotation INTEGER PRIMARY KEY, entity TEXT NOT NULL) STRICT;
    CREATE INDEX IF NOT EXISTS entity_mention_entity ON entity_mention (entity);
    CREATE TABLE IF NOT EXISTS term (entity TEXT NOT NULL, key TEXT NOT NULL, PRIMARY KEY (key, entity)) STRICT;
    CREATE TABLE IF NOT EXISTS term_name (
        entity TEXT NOT NULL,
        name TEXT NOT NULL,
        key TEXT NOT NULL,
        PRIMARY KEY (key, entity, name)
    ) STRICT;
    CREATE VIRTUAL TABLE IF NOT EXISTS term_words USING fts5 (entity UNINDEXED, key, tokenize = 'porter unicode61 remove_diacritics 2');
    CREATE VIRTUAL TABLE IF NOT EXISTS term_grams USING fts5 (entity UNINDEXED, key, tokenize = 'trigram');
    CREATE TABLE IF NOT EXISTS trigram_name (
        id INTEGER PRIMARY KEY,
        entity TEXT NOT NULL,
        key TEXT NOT NULL,
        size INTEGER NOT NULL,
        UNIQUE (entity, key)
    ) STRICT;
    CREATE TABLE IF NOT EXISTS trigram (gram TEXT NOT NULL, name INTEGER NOT NULL, PRIMARY KEY (gram, name)) STRICT, WITHOUT ROWID;
    """


def projections() -> tuple[str, ...]:
    return (
        "label",
        "current",
        "current_reference",
        "label_history",
        "history",
        "description",
        "description_history",
        "alias",
        "redirect",
        "entity_mention",
        "term",
        "term_name",
        "term_words",
        "term_grams",
        "trigram_name",
        "trigram",
    )


def write_ahead(connection: sqlite3.Connection, deadline: float) -> None:
    while True:
        try:
            connection.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.01)
        else:
            return


def now() -> datetime:
    return datetime.now(UTC)


def encoded(value: EntityValue | StringValue | DecimalValue | DateTimeValue) -> tuple[str, str]:
    match value:
        case EntityValue(id=entity):
            return "entity", entity
        case StringValue(value=text):
            return "string", text
        case DecimalValue(value=number):
            return "decimal", str(number)
        case DateTimeValue(value=moment):
            return "dateTime", moment.isoformat()


def decoded(kind: str, text: str) -> EntityValue | StringValue | DecimalValue | DateTimeValue:
    match kind:
        case "entity":
            return EntityValue(id=text)
        case "string":
            return StringValue(value=text)
        case "decimal":
            return DecimalValue(value=Decimal(text))
        case _:
            return DateTimeValue(value=datetime.fromisoformat(text))


def rows(connection: sqlite3.Connection, query: str, *args: str | float | None) -> list[tuple[str | int | None, ...]]:
    return [tuple(row) for row in connection.execute(query, args).fetchall()]


def text(value: str | int | None) -> str:
    match value:
        case str():
            return value
        case _:
            raise TypeError(value)


def number(value: str | int | None) -> int:
    match value:
        case int():
            return value
        case _:
            raise TypeError(value)


class Store:
    def __init__(self, path: Path, base: str | None = None) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, timeout=60, isolation_level=None, check_same_thread=False)
        if (before := found(self.connection)).owner == Owner.OTHER:
            self.connection.close()
            raise ForeignDatabase(str(path), before.refusal(path))
        write_ahead(self.connection, time.monotonic() + 60)
        self.connection.execute("PRAGMA synchronous=FULL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        try:
            with self.transaction():
                self.claim(base)
        except ForeignDatabase:
            self.connection.close()
            raise

    def claim(self, base: str | None) -> None:
        match (seen := found(self.connection)).owner:
            case Owner.OTHER:
                raise ForeignDatabase(str(self.path), seen.refusal(self.path))
            case Owner.UNSTAMPED:
                self.connection.execute(f"PRAGMA application_id = {application_id()}")
                self.upgrade()
            case Owner.EMPTY:
                self.create(base)
            case Owner.ATLAS:
                self.upgrade()

    def upgrade(self) -> None:
        stale = self.setting("projection") != projection_version()
        if stale:
            self.connection.execute("DROP TABLE IF EXISTS term_words")
        for part in schema().split(";\n"):
            if part.strip():
                self.connection.execute(part)
        if stale:
            self.replay()
            self.name_inventory()
        self.connection.execute("INSERT OR REPLACE INTO setting VALUES ('projection', ?)", (projection_version(),))

    def create(self, base: str | None) -> None:
        self.connection.execute(f"PRAGMA application_id = {application_id()}")
        for part in schema().split(";\n"):
            if part.strip():
                self.connection.execute(part)
        self.connection.execute("INSERT INTO setting VALUES ('base', ?)", (base or f"{default_base()}{uuid.uuid4()}:",))
        self.apply(server_agent(), [Create(prefix=prefix_of(start), label=label) for start, label in starting()])
        self.connection.execute("INSERT INTO setting VALUES ('projection', ?)", (projection_version(),))

    def close(self) -> None:
        self.connection.close()

    def setting(self, name: str) -> str | None:
        found = rows(self.connection, "SELECT value FROM setting WHERE name = ?", name)
        return text(found[0][0]) if found else None

    @property
    def base(self) -> str:
        return text(rows(self.connection, "SELECT value FROM setting WHERE name = 'base'")[0][0])

    @contextmanager
    def transaction(self) -> Generator[None]:
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.connection.execute("ROLLBACK")
            raise
        self.connection.execute("COMMIT")

    def mint(self, prefix: str) -> str:
        found = rows(self.connection, "SELECT last FROM counter WHERE prefix = ?", prefix)
        last = number(found[0][0]) + 1 if found else 1
        self.connection.execute("INSERT OR REPLACE INTO counter VALUES (?, ?)", (prefix, last))
        return f"{prefix}{last}"

    def reference(self, agent: Agent, material: str) -> str:
        found = rows(
            self.connection,
            "SELECT id FROM reference WHERE agent = ? AND material = ?",
            agent.model_dump_json(),
            material,
        )
        if found:
            return text(found[0][0])
        made = self.mint("R")
        self.connection.execute("INSERT INTO reference VALUES (?, ?, ?)", (made, agent.model_dump_json(), material))
        return made

    def write(self, agent: Agent, edits: Sequence[Edits]) -> list[EntityId]:
        with self.transaction():
            return self.apply(agent, edits)

    def apply(self, agent: Agent, edits: Sequence[Edits]) -> list[EntityId]:
        at = now()
        touched: list[EntityId] = []
        for edit in edits:
            match edit:
                case Merge():
                    touched.append(self.merge(agent, at, edit))
                case _:
                    entity, body = self.edited(edit)
                    if changed(body):
                        self.record(agent, at, entity, body)
                    touched.append(entity)
        return touched

    def edited(self, edit: Create | Update | Remove | Terms | Mentions) -> tuple[EntityId, Body]:
        match edit:
            case Create(
                prefix=prefix, label=label, description=description, aliases=aliases, claims=claims, mentions=mentions
            ):
                if label is None and description is None and not aliases and not claims:
                    raise EmptyEntity("a new entity needs a label, a description, an alias or a statement")
                self.unique(label, description, set())
                entity = self.mint(prefix)
                self.connection.execute("INSERT INTO entity VALUES (?)", (entity,))
                merged = self.merged(entity, claims, [], {})
                return entity, merged.model_copy(
                    update={
                        "label": label,
                        "set_label": label is not None,
                        "description": description,
                        "set_description": description is not None,
                        "aliases_added": sorted({each for each in aliases if each != label}),
                        "mentions_added": sorted(set(mentions)),
                    }
                )
            case Mentions(entity=entity, add=added, remove=dropped, add_aliases=spellings):
                self.live(entity)
                held = set(self.mentions(entity))
                names = {*self.aliases(entity), self.label(entity)}
                return entity, Body(
                    aliases_added=sorted({each for each in spellings if each not in names}),
                    mentions_added=sorted(set(added) - held),
                    mentions_removed=sorted(set(dropped) & held),
                )
            case Update(entity=entity, add=claims, remove=removed):
                self.live(entity)
                held = {statement.id: statement for statement in self.statements(entity)}
                unknown = [each for each in removed if each not in held]
                if unknown:
                    raise UnknownStatement(f"{entity} has no statements {unknown}")
                return entity, self.merged(entity, claims, removed, held)
            case Terms(entity=entity, label=label, description=description, add_aliases=added, remove_aliases=dropped):
                self.live(entity)
                held = set(self.aliases(entity))
                unknown = sorted(set(dropped) - held)
                if unknown:
                    raise UnknownAlias(f"{entity} has no aliases {unknown}")
                old_label, old_description = self.label(entity), self.description(entity)
                new_label = old_label if label is None else label
                new_description = old_description if description is None else description
                if (new_label, new_description) != (old_label, old_description):
                    self.unique(new_label, new_description, {entity})
                kept = held - set(dropped)
                return entity, Body(
                    label=new_label,
                    set_label=new_label != old_label,
                    description=new_description,
                    set_description=new_description != old_description,
                    aliases_added=sorted({each for each in added if each not in kept and each != new_label}),
                    aliases_removed=sorted(set(dropped)),
                )
            case Remove(entity=entity):
                self.live(entity)
                return entity, Body(
                    set_label=self.label(entity) is not None,
                    set_description=self.description(entity) is not None,
                    aliases_removed=self.aliases(entity),
                    removed=[statement.id for statement in self.statements(entity)],
                )

    def merge(self, agent: Agent, at: datetime, edit: Merge) -> EntityId:
        kept, gone = sorted(edit.entities, key=lambda each: int(each[1:]))
        self.matchable(kept)
        self.matchable(gone)
        for entity in (kept, gone):
            if self.inventoried(entity):
                raise Inventoried(entity)
        label, description = self.label(kept), self.description(kept)
        gone_label, gone_description = self.label(gone), self.description(gone)
        new_label = gone_label if label is None else label
        new_description = gone_description if description is None else description
        if (new_label, new_description) != (label, description):
            self.unique(new_label, new_description, {kept, gone})
        held = {statement.id: statement for statement in self.statements(kept)}
        moved = [
            Claim(property=each.property, value=each.value, references=each.references)
            for each in self.statements(gone)
        ]
        kept_names = {*self.aliases(kept), new_label}
        gone_mentions = self.mentions(gone)
        descriptions = self.descriptions(gone)
        names = {*self.aliases(gone), *([gone_label] if gone_label is not None else [])}
        self.record(
            agent,
            at,
            gone,
            Body(
                set_label=gone_label is not None,
                set_description=gone_description is not None,
                aliases_removed=self.aliases(gone),
                redirect=kept,
                removed=[statement.id for statement in self.statements(gone)],
                mentions_removed=gone_mentions,
            ),
        )
        body = self.merged(kept, moved, [], held).model_copy(
            update={
                "label": new_label,
                "set_label": new_label != label,
                "description": new_description,
                "set_description": new_description != description,
                "aliases_added": sorted(names - kept_names),
                "mentions_added": gone_mentions,
            }
        )
        if changed(body):
            self.record(agent, at, kept, body)
        known = self.descriptions(kept)
        if carried := [each for each in descriptions if each not in known]:
            for each in [*carried, new_description]:
                self.record(agent, at, kept, Body(description=each, set_description=True))
        return kept

    def descriptions(self, entity: EntityId) -> list[str]:
        return list(
            dict.fromkeys(
                text(found)
                for (found,) in rows(
                    self.connection,
                    "SELECT description FROM description_history WHERE entity = ? AND description IS NOT NULL "
                    "ORDER BY from_seq",
                    entity,
                )
            )
        )

    def unique(self, label: str | None, description: str | None, besides: set[str]) -> None:
        if label is None or description is None:
            return
        key = normalized(label)
        for entity, found in rows(
            self.connection,
            "SELECT d.entity, l.label FROM description d JOIN label l ON l.entity = d.entity "
            "WHERE d.key = ? "
            "ORDER BY CAST(substr(d.entity, 2) AS INTEGER)",
            normalized(description),
        ):
            if text(entity) not in besides and not built_in(text(entity)) and normalized(text(found)) == key:
                raise Duplicate(text(entity), label, description)

    def merged(self, entity: EntityId, claims: list[Claim], removed: list[str], held: dict[str, Statement]) -> Body:
        dropped = set(removed)
        pending: dict[tuple[str, tuple[str, str]], Claim] = {}
        for claim in claims:
            key = (claim.property, encoded(claim.value))
            earlier = pending.get(key)
            pending[key] = (
                claim
                if earlier is None
                else earlier.model_copy(update={"references": earlier.references | claim.references})
            )
        kept = {(each.property, encoded(each.value)): each for key, each in held.items() if key not in dropped}
        added: list[Claim] = []
        for key, claim in pending.items():
            match kept.get(key):
                case Statement(references=references) if claim.references <= references:
                    continue
                case Statement(id=old, references=references):
                    dropped.add(old)
                    added.append(claim.model_copy(update={"references": references | claim.references}))
                case _:
                    added.append(claim)
        return Body(added=self.made(entity, added), removed=[each for each in held if each in dropped])

    def made(self, entity: EntityId, claims: list[Claim]) -> list[Statement]:
        for claim in claims:
            self.known(claim.property)
            match claim.value:
                case EntityValue(id=value):
                    self.known(value)
                case _:
                    pass
            for reference in claim.references:
                if not rows(self.connection, "SELECT 1 FROM reference WHERE id = ?", reference):
                    raise UnknownReference(reference)
        return [Statement(id=self.mint("S"), subject=entity, **claim.model_dump()) for claim in claims]

    def known(self, entity: str) -> None:
        if not rows(self.connection, "SELECT 1 FROM entity WHERE id = ?", entity):
            raise UnknownEntity(entity)

    def matchable(self, entity: str) -> None:
        self.live(entity)
        if built_in(entity):
            raise BuiltIn(entity)

    def name_inventory(self) -> None:
        for entity in self.entities():
            if self.label(entity) is not None or not self.inventoried(entity):
                continue
            match self.place(entity):
                case None:
                    continue
                case path:
                    try:
                        self.apply(server_agent(), [Terms(entity=entity, **inventory_terms(path, self.kind(entity)))])
                    except Duplicate:
                        continue

    def place(self, entity: str) -> Path | None:
        match rows(
            self.connection,
            "SELECT r.material, CASE c.property WHEN ? THEN c.value ELSE '' END FROM current c "
            "JOIN current_reference u ON u.statement = c.statement JOIN reference r ON r.id = u.reference "
            "WHERE c.subject = ? AND c.property IN (?, ?) AND c.value_type = 'string' "
            "ORDER BY CAST(substr(c.statement, 2) AS INTEGER), CAST(substr(r.id, 2) AS INTEGER) LIMIT 1",
            Start.PATH.value,
            entity,
            Start.PATH.value,
            Start.LOCATION.value,
        ):
            case [(str(survey), str(path))]:
                return Path(unquote(urlparse(survey).path)) / path
            case _:
                return None

    def kind(self, entity: str) -> Start:
        return (
            Start.FILE
            if any(
                each.property == Start.INSTANCE_OF and each.value == EntityValue(id=Start.FILE)
                for each in self.statements(entity)
            )
            else Start.DIRECTORY
        )

    def inventoried_at(self, path: str) -> EntityId | None:
        found = [
            text(entity)
            for (entity,) in rows(
                self.connection,
                "SELECT entity FROM label WHERE label = ? ORDER BY CAST(substr(entity, 2) AS INTEGER)",
                path,
            )
            if self.inventoried(text(entity))
        ]
        return found[0] if found else None

    def inventoried(self, entity: str) -> bool:
        return any(
            statement.property == Start.INSTANCE_OF
            and statement.value in (EntityValue(id=Start.FILE), EntityValue(id=Start.DIRECTORY))
            for statement in self.statements(entity)
        )

    def live(self, entity: str) -> None:
        self.known(entity)
        target = self.redirect(entity)
        if target is not None:
            raise Redirected(entity, self.target(entity))

    def record(self, agent: Agent, at: datetime, entity: EntityId, body: Body) -> None:
        seq = number(rows(self.connection, "SELECT count(*) FROM change WHERE entity = ?", entity)[0][0]) + 1
        cursor = self.connection.execute(
            "INSERT INTO change (entity, seq, agent, at, body) VALUES (?, ?, ?, ?, ?)",
            (entity, seq, agent.model_dump_json(), at.isoformat(), body.model_dump_json()),
        )
        self.project(
            Change(number=cursor.lastrowid or 0, entity=entity, seq=seq, agent=agent, at=at, body=body),
        )

    def project(self, change: Change) -> None:
        body = change.body
        for statement in body.removed:
            self.connection.execute("DELETE FROM current WHERE statement = ?", (statement,))
            self.connection.execute("DELETE FROM current_reference WHERE statement = ?", (statement,))
            self.connection.execute("UPDATE history SET to_seq = ? WHERE statement = ?", (change.seq, statement))
        for statement in body.added:
            kind, value = encoded(statement.value)
            self.connection.execute(
                "INSERT INTO current VALUES (?, ?, ?, ?, ?)",
                (statement.id, statement.subject, statement.property, kind, value),
            )
            self.connection.executemany(
                "INSERT INTO current_reference VALUES (?, ?)",
                [(statement.id, reference) for reference in sorted(statement.references)],
            )
            self.connection.execute(
                "INSERT INTO history VALUES (?, ?, ?, ?, NULL)",
                (statement.id, statement.model_dump_json(), statement.subject, change.seq),
            )
        if body.set_label:
            self.connection.execute("DELETE FROM label WHERE entity = ?", (change.entity,))
            if body.label is not None:
                self.connection.execute("INSERT INTO label VALUES (?, ?)", (change.entity, body.label))
            self.connection.execute(
                "UPDATE label_history SET to_seq = ? WHERE entity = ? AND to_seq IS NULL", (change.seq, change.entity)
            )
            self.connection.execute(
                "INSERT INTO label_history VALUES (?, ?, ?, NULL)", (change.entity, body.label, change.seq)
            )
        if body.set_description:
            self.connection.execute("DELETE FROM description WHERE entity = ?", (change.entity,))
            if body.description is not None:
                self.connection.execute(
                    "INSERT INTO description VALUES (?, ?, ?)",
                    (change.entity, body.description, normalized(body.description)),
                )
            self.connection.execute(
                "UPDATE description_history SET to_seq = ? WHERE entity = ? AND to_seq IS NULL",
                (change.seq, change.entity),
            )
            self.connection.execute(
                "INSERT INTO description_history VALUES (?, ?, ?, NULL)", (change.entity, body.description, change.seq)
            )
        self.connection.executemany(
            "DELETE FROM alias WHERE entity = ? AND alias = ?", [(change.entity, each) for each in body.aliases_removed]
        )
        self.connection.executemany(
            "INSERT INTO alias VALUES (?, ?)", [(change.entity, each) for each in body.aliases_added]
        )
        if body.redirect is not None:
            self.connection.execute("INSERT INTO redirect VALUES (?, ?)", (change.entity, body.redirect))
        self.connection.executemany(
            "DELETE FROM entity_mention WHERE annotation = ? AND entity = ?",
            [(each, change.entity) for each in body.mentions_removed],
        )
        self.connection.executemany(
            "INSERT INTO entity_mention VALUES (?, ?)", [(each, change.entity) for each in body.mentions_added]
        )
        if body.set_label or body.aliases_added or body.aliases_removed:
            self.index(change.entity)

    def index(self, entity: str) -> None:
        if held := rows(self.connection, "SELECT id, key FROM trigram_name WHERE entity = ?", entity):
            self.connection.executemany(
                "DELETE FROM trigram WHERE gram = ? AND name = ?",
                [(gram, number(name)) for name, key in held for gram in grams(text(key))],
            )
            for table in ("term", "term_name", "term_words", "term_grams", "trigram_name"):
                self.connection.execute(f"DELETE FROM {table} WHERE entity = ?", (entity,))
        names = self.names(entity)
        keys = sorted({spelled(name) for name in names if spelled(name)})
        for table in ("term", "term_words", "term_grams"):
            self.connection.executemany(f"INSERT INTO {table} VALUES (?, ?)", [(entity, key) for key in keys])
        self.connection.executemany(
            "INSERT OR IGNORE INTO term_name VALUES (?, ?, ?)",
            [(entity, name, key) for name in names if (key := normalized(name))],
        )
        for key in keys:
            pieces = grams(key)
            [(name,)] = rows(
                self.connection,
                "INSERT INTO trigram_name (entity, key, size) VALUES (?, ?, ?) RETURNING id",
                entity,
                key,
                len(pieces),
            )
            self.connection.executemany("INSERT INTO trigram VALUES (?, ?)", [(gram, name) for gram in pieces])

    def names(self, entity: str) -> list[str]:
        label = self.label(entity)
        return [*([label] if label is not None else []), *self.aliases(entity)]

    def rebuild(self) -> None:
        with self.transaction():
            self.replay()

    def replay(self) -> None:
        for table in projections():
            self.connection.execute(f"DELETE FROM {table}")
        for change in self.log():
            self.project(change)

    def log(self) -> list[Change]:
        return [
            Change(
                number=number(found),
                entity=text(entity),
                seq=number(seq),
                agent=Agent.model_validate_json(text(agent)),
                at=datetime.fromisoformat(text(at)),
                body=Body.model_validate_json(text(body)),
            )
            for found, entity, seq, agent, at, body in rows(
                self.connection, "SELECT number, entity, seq, agent, at, body FROM change ORDER BY number"
            )
        ]

    def label(self, entity: str) -> str | None:
        found = rows(self.connection, "SELECT label FROM label WHERE entity = ?", entity)
        return text(found[0][0]) if found else None

    def statements(self, entity: str) -> list[Statement]:
        references: dict[str, set[str]] = {}
        for statement, reference in rows(
            self.connection,
            "SELECT r.statement, r.reference FROM current_reference r JOIN current c ON c.statement = r.statement "
            "WHERE c.subject = ?",
            entity,
        ):
            references.setdefault(text(statement), set()).add(text(reference))
        return [
            Statement(
                id=text(statement),
                subject=entity,
                property=text(prop),
                value=decoded(text(kind), text(value)),
                references=frozenset(references[text(statement)]),
            )
            for statement, prop, kind, value in rows(
                self.connection,
                "SELECT statement, property, value_type, value FROM current WHERE subject = ? "
                "ORDER BY CAST(substr(statement, 2) AS INTEGER)",
                entity,
            )
        ]

    def description(self, entity: str) -> str | None:
        found = rows(self.connection, "SELECT description FROM description WHERE entity = ?", entity)
        return text(found[0][0]) if found else None

    def aliases(self, entity: str) -> list[str]:
        return [
            text(alias)
            for (alias,) in rows(self.connection, "SELECT alias FROM alias WHERE entity = ? ORDER BY alias", entity)
        ]

    def mentions(self, entity: str) -> list[int]:
        return [
            number(found)
            for (found,) in rows(
                self.connection, "SELECT annotation FROM entity_mention WHERE entity = ? ORDER BY annotation", entity
            )
        ]

    def holders(self, annotations: list[int]) -> dict[EntityId, list[int]]:
        held: dict[EntityId, list[int]] = {}
        for annotation in annotations:
            for (entity,) in rows(
                self.connection, "SELECT entity FROM entity_mention WHERE annotation = ?", annotation
            ):
                held.setdefault(text(entity), []).append(annotation)
        return held

    def redirect(self, entity: str) -> EntityId | None:
        found = rows(self.connection, "SELECT target FROM redirect WHERE entity = ?", entity)
        return text(found[0][0]) if found else None

    def redirects(self) -> list[tuple[EntityId, EntityId]]:
        return [
            (text(entity), text(target))
            for entity, target in rows(
                self.connection, "SELECT entity, target FROM redirect ORDER BY CAST(substr(entity, 2) AS INTEGER)"
            )
        ]

    def target(self, entity: str) -> EntityId:
        seen = [entity]
        while (found := self.redirect(seen[-1])) is not None and found not in seen:
            seen.append(found)
        return seen[-1]

    def findable(self, entity: str) -> bool:
        return in_scope(entity) and not rows(
            self.connection,
            "SELECT 1 FROM change WHERE entity = ? AND seq = 1 AND agent = ? "
            "AND NOT EXISTS (SELECT 1 FROM entity_mention m WHERE m.entity = change.entity)",
            entity,
            worker_agent().model_dump_json(),
        )

    def terms(self, name: str, limit: int) -> dict[EntityId, str]:
        threshold = trigram_threshold()
        key, split = spelled(name), words(name)
        same = rows(
            self.connection,
            "SELECT entity, key FROM term WHERE key = ? ORDER BY CAST(substr(entity, 2) AS INTEGER)",
            key,
        )
        worded = (
            rows(
                self.connection,
                "SELECT entity, key FROM term_words WHERE term_words MATCH ? ORDER BY rank",
                any_of(split),
            )
            if split
            else []
        )
        found = self.first([*same, *worded], {}, limit)
        return (
            found
            if len(found) == limit
            else self.first([*self.containing(split), *self.similar(key, threshold)], found, limit)
        )

    def containing(self, split: list[str]) -> list[tuple[str | int | None, ...]]:
        wanted = any_of([word for word in split if len(word) >= 3])
        return (
            rows(self.connection, "SELECT entity, key FROM term_grams WHERE term_grams MATCH ? ORDER BY rank", wanted)
            if wanted
            else []
        )

    def first(
        self, found: Sequence[tuple[str | int | None, ...]], earlier: dict[EntityId, str], limit: int
    ) -> dict[EntityId, str]:
        kept = {**earlier}
        for entity, key in found:
            if len(kept) == limit:
                break
            if text(entity) not in kept and self.findable(text(entity)):
                kept[text(entity)] = text(key)
        return kept

    def similar(self, key: str, threshold: float) -> list[tuple[str | int | None, ...]]:
        pieces = grams(key)
        return rows(
            self.connection,
            "WITH near AS MATERIALIZED ("
            "SELECT t.name, COUNT(*) AS shared FROM json_each(?1) g CROSS JOIN trigram t ON t.gram = g.value "
            "GROUP BY t.name HAVING CAST(COUNT(*) AS REAL) / ?2 >= ?3"
            "), scored AS ("
            "SELECT n.entity, n.key, CAST(near.shared AS REAL) / (?2 + n.size - near.shared) AS similarity "
            "FROM near JOIN trigram_name n ON n.id = near.name"
            ") SELECT entity, key FROM scored WHERE similarity >= ?3 "
            "ORDER BY similarity DESC, CAST(substr(entity, 2) AS INTEGER), key",
            json.dumps(sorted(pieces)),
            len(pieces),
            threshold,
        )

    def candidates(self, name: str, limit: int) -> list[Candidate]:
        return [
            Candidate(id=entity, label=self.label(entity), description=self.description(entity))
            for entity in self.terms(name, limit)
        ]

    def exact(self, name: str) -> dict[EntityId, str]:
        found: dict[EntityId, str] = {}
        for entity, held in rows(
            self.connection,
            "SELECT entity, name FROM term_name WHERE key = ? ORDER BY CAST(substr(entity, 2) AS INTEGER)",
            normalized(name),
        ):
            if self.findable(text(entity)):
                found.setdefault(text(entity), text(held))
        return {
            entity: next(each for each in self.names(entity) if normalized(each) == normalized(held))
            for entity, held in found.items()
        }

    def search(self, name: str, limit: int) -> list[Hit]:
        found = self.exact(name) or {
            entity: next(each for each in self.names(entity) if spelled(each) == key)
            for entity, key in self.terms(name, limit).items()
        }
        return [
            Hit(id=entity, label=self.label(entity), description=self.description(entity), match=match)
            for entity, match in found.items()
        ]

    def removed(self, entity: str) -> bool:
        return (
            self.label(entity) is None
            and self.description(entity) is None
            and not self.aliases(entity)
            and not rows(self.connection, "SELECT 1 FROM current WHERE subject = ?", entity)
        )

    def ref(self, entity: str) -> Ref:
        return Ref(id=entity, removed=self.removed(entity))

    def read(self, statement: Statement) -> Read:
        match statement.value:
            case EntityValue(id=value):
                shown: Ref | StringValue | DecimalValue | DateTimeValue = self.ref(value)
            case other:
                shown = other
        return Read(
            id=statement.id,
            property=self.ref(statement.property),
            value=shown,
            references=sorted(statement.references, key=lambda each: int(each[1:])),
        )

    def entity(self, entity: str) -> Entity:
        self.known(entity)
        return Entity(
            id=entity,
            label=self.label(entity),
            removed=self.removed(entity),
            statements=[self.read(statement) for statement in self.statements(entity)],
        )

    def history(self, entity: str) -> list[Step]:
        self.known(entity)
        added = [
            (number(start), number(end) if end is not None else None, Statement.model_validate_json(text(body)))
            for body, start, end in rows(
                self.connection, "SELECT body, from_seq, to_seq FROM history WHERE subject = ?", entity
            )
        ]
        labels = [
            (number(start), number(end) if end is not None else None, None if label is None else text(label))
            for label, start, end in rows(
                self.connection, "SELECT label, from_seq, to_seq FROM label_history WHERE entity = ?", entity
            )
        ]
        descriptions = [
            (number(start), number(end) if end is not None else None, None if found is None else text(found))
            for found, start, end in rows(
                self.connection,
                "SELECT description, from_seq, to_seq FROM description_history WHERE entity = ?",
                entity,
            )
        ]
        return [
            Step(
                seq=seq,
                at=datetime.fromisoformat(text(at)),
                agent=Agent.model_validate_json(text(agent)),
                label=next((label for start, end, label in labels if alive(start, end, seq)), None),
                description=next((found for start, end, found in descriptions if alive(start, end, seq)), None),
                statements=sorted(
                    (statement for start, end, statement in added if alive(start, end, seq)),
                    key=lambda each: int(each.id[1:]),
                ),
            )
            for seq, at, agent in [
                (number(seq), at, agent)
                for seq, at, agent in rows(
                    self.connection, "SELECT seq, at, agent FROM change WHERE entity = ? ORDER BY seq", entity
                )
            ]
        ]

    def references(self) -> list[Reference]:
        return [
            Reference(id=text(found), agent=Agent.model_validate_json(text(agent)), material=text(material))
            for found, agent, material in rows(
                self.connection, "SELECT id, agent, material FROM reference ORDER BY CAST(substr(id, 2) AS INTEGER)"
            )
        ]

    def entities(self) -> list[EntityId]:
        return [
            text(found)
            for (found,) in rows(
                self.connection, "SELECT id FROM entity ORDER BY substr(id, 1, 1), CAST(substr(id, 2) AS INTEGER)"
            )
        ]

    def scoped(self, entity: str) -> list[Scoped]:
        self.known(entity)
        seen: list[str] = []
        at: str | None = entity
        while at is not None and at not in seen and not self.removed(at):
            seen.append(at)
            at = next(
                (
                    value.id
                    for statement in self.statements(at)
                    if statement.property == Start.PART_OF
                    for value in [statement.value]
                    if isinstance(value, EntityValue)
                ),
                None,
            )
        return [
            Scoped(scope=scope, statements=[self.read(statement) for statement in self.statements(scope)])
            for scope in seen
        ]

    def with_value(self, prop: str, value: EntityValue | StringValue | DecimalValue | DateTimeValue) -> list[EntityId]:
        kind, encoded_value = encoded(value)
        return [
            text(subject)
            for (subject,) in rows(
                self.connection,
                "SELECT DISTINCT subject FROM current WHERE property = ? AND value_type = ? AND value = ? "
                "ORDER BY CAST(substr(subject, 2) AS INTEGER)",
                prop,
                kind,
                encoded_value,
            )
        ]

    def files(self, source: str) -> list[tuple[EntityId, str, str | None]]:
        top = self.label(source)
        found = [
            (text(entity), relative(top, label, text(path)), None if reason is None else text(reason))
            for entity, label, path, reason in rows(
                self.connection,
                "WITH RECURSIVE below(id) AS (SELECT ? UNION SELECT c.subject FROM below b CROSS JOIN current c "
                "ON c.property = ? AND c.value_type = 'entity' AND c.value = b.id) "
                "SELECT b.id, l.label, "
                "(SELECT p.value FROM current p WHERE p.subject = b.id AND p.property = ? AND p.value_type = 'string' "
                "ORDER BY CAST(substr(p.statement, 2) AS INTEGER) LIMIT 1), "
                "(SELECT r.value FROM current r WHERE r.subject = b.id AND r.property = ? "
                "AND r.value_type = 'string' ORDER BY CAST(substr(r.statement, 2) AS INTEGER) LIMIT 1) "
                "FROM below b "
                "CROSS JOIN current k ON k.subject = b.id AND k.property = ? AND +k.value_type = 'entity' AND +k.value = ? "
                "LEFT JOIN label l ON l.entity = b.id",
                source,
                Start.PART_OF.value,
                Start.PATH.value,
                Start.INVENTORY_REASON.value,
                Start.INSTANCE_OF.value,
                Start.FILE.value,
            )
        ]
        return sorted(found, key=lambda each: each[1])

    def inside(self, entity: str) -> list[EntityId]:
        return [
            text(found)
            for (found,) in rows(
                self.connection,
                "WITH RECURSIVE below(id) AS (SELECT ? UNION SELECT c.subject FROM below b CROSS JOIN current c "
                "ON c.property = ? AND c.value_type = 'entity' AND c.value = b.id) "
                "SELECT id FROM below WHERE id != ? ORDER BY CAST(substr(id, 2) AS INTEGER)",
                entity,
                Start.PART_OF.value,
                entity,
            )
        ]


def prefix_of(start: Start) -> Literal["P", "Q"]:
    match start.value[0]:
        case "P":
            return "P"
        case _:
            return "Q"


class InventoryTerms(TypedDict):
    label: str
    description: str
    add_aliases: list[str]


def inventory_terms(path: Path, start: Start) -> InventoryTerms:
    name = path.name
    return InventoryTerms(
        label=str(path),
        description="file in the inventory" if start == Start.FILE else "directory in the inventory",
        add_aliases=[name] if normalized(name) else [],
    )


def relative(top: str | None, label: str | int | None, path: str) -> str:
    match top, label:
        case str(), str():
            return str(PurePosixPath(label).relative_to(top))
        case _:
            return path


def projection_version() -> str:
    return "terms-5"


def setting(name: str, default: str, most: float = math.inf) -> float:
    accepted = "a number above 0" if most == math.inf else f"a number above 0 and at most {most:g}"
    raw = os.environ.get(name, default)
    try:
        value = float(raw)
    except ValueError:
        raise BadLimit(name, raw, f"{name} is {raw!r}, which is not a number", accepted) from None
    if not 0 < value <= most:
        raise BadLimit(name, raw, f"{name} is {raw!r}, which is not {accepted.removeprefix('a number ')}", accepted)
    return value


def trigram_threshold() -> float:
    return setting("DATA_ATLAS_TRIGRAM_THRESHOLD", "0.3", 1)


def built_in(entity: str) -> bool:
    return entity in {start.value for start in Start}


def in_scope(entity: str) -> bool:
    return entity.startswith("Q") and not built_in(entity)


def any_of(words: list[str]) -> str:
    return " OR ".join(f'"{word}"' for word in words)


def changed(body: Body) -> bool:
    return any(
        (
            body.set_label,
            body.set_description,
            body.aliases_added,
            body.aliases_removed,
            body.redirect,
            body.added,
            body.removed,
            body.mentions_added,
            body.mentions_removed,
        )
    )


def alive(start: int, end: int | None, seq: int) -> bool:
    return start <= seq and (end is None or end > seq)


def application_id() -> int:
    return int.from_bytes(b"DATL")


class Owner(StrEnum):
    ATLAS = "atlas"
    UNSTAMPED = "unstamped"
    EMPTY = "empty"
    OTHER = "other"


def default_base() -> str:
    return "urn:data-atlas:"


class Found(Closed):
    stamp: int
    names: frozenset[str]
    atlas_base: bool

    @property
    def owner(self) -> Owner:
        match self.stamp:
            case stamp if stamp == application_id() and "setting" in self.names:
                return Owner.ATLAS
            case stamp if stamp in (0, application_id()) and not self.names:
                return Owner.EMPTY
            case 0 if self.atlas_base:
                return Owner.UNSTAMPED
            case _:
                return Owner.OTHER

    def refusal(self, path: Path) -> str:
        shown = ", ".join(sorted(self.names)) or "none"
        match self.stamp:
            case 0:
                stamp = "no application id"
            case stamp:
                stamp = f"application id {stamp}, not the Data Atlas id {application_id()}"
        return (
            f"{path} is a SQLite database of another program, not of Data Atlas: it has {stamp}, "
            f"no Data Atlas base setting, and these tables and indexes: {shown}"
        )


def found(connection: sqlite3.Connection) -> Found:
    began = not connection.in_transaction
    if began:
        connection.execute("BEGIN")
    try:
        names = frozenset(text(name) for (name,) in rows(connection, "SELECT name FROM sqlite_master"))
        return Found(
            stamp=number(rows(connection, "PRAGMA application_id")[0][0]),
            names=names,
            atlas_base="setting" in names
            and bool(
                rows(
                    connection,
                    "SELECT 1 FROM setting WHERE name = 'base' AND substr(value, 1, length(?)) = ?",
                    default_base(),
                    default_base(),
                )
            ),
        )
    finally:
        if began:
            connection.execute("COMMIT")


def sqlite_header() -> bytes:
    return b"SQLite format 3\x00"


def database_path() -> Path:
    match os.environ.get("DATA_ATLAS_DATABASE", "").strip():
        case "":
            raise BadSetting(None, "DATA_ATLAS_DATABASE is not set; it names the database file")
        case found:
            path = Path(found).expanduser().resolve()
    if path.is_dir():
        raise BadSetting(found, f"DATA_ATLAS_DATABASE names {path}, which is a folder")
    if path.is_file() and path.stat().st_size and path.read_bytes()[: len(sqlite_header())] != sqlite_header():
        raise BadSetting(found, f"DATA_ATLAS_DATABASE names {path}, which is not a SQLite database file")
    return path


def opened(database: Path) -> Store:
    return Store(database)


class NoDatabase(FileNotFoundError):
    def __init__(self, path: Path) -> None:
        self.path = path
        super().__init__(f"no database at {path}")


def existing(database: Path) -> Store:
    if not database.is_file():
        raise NoDatabase(database)
    return Store(database)
