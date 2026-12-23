from collections.abc import Sequence
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from pydantic import AwareDatetime

from agent_skills_mcp.atlas.atlas import Atlas
from agent_skills_mcp.atlas.chunks import RangeId
from agent_skills_mcp.atlas.editing import Edits
from agent_skills_mcp.atlas.inventory import Reason, Row
from agent_skills_mcp.atlas.listing import resolve_location
from agent_skills_mcp.atlas.opening import open_atlas, open_existing_atlas, read_atlas
from agent_skills_mcp.atlas.records import (
    Agent,
    Closed,
    DateTimeValue,
    DecimalValue,
    EntityId,
    EntityValue,
    Statement,
    StringValue,
)
from agent_skills_mcp.atlas.rows import fetch_rows, require_number, require_text
from agent_skills_mcp.atlas.search import Candidate
from agent_skills_mcp.atlas.settings import DatabaseSettings, SearchSettings, load_settings
from agent_skills_mcp.atlas.tagging import NotSurveyed
from agent_skills_mcp.atlas.upgrading import replay_changes
from agent_skills_mcp.atlas.vocabulary import Start


class Ref(Closed):
    id: EntityId
    removed: bool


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


def is_alive(start: int, end: int | None, seq: int) -> bool:
    return start <= seq and (end is None or end > seq)


def build_ref(atlas: Atlas, entity: str) -> Ref:
    return Ref(id=entity, removed=atlas.entities.is_removed(entity))


def build_read(atlas: Atlas, statement: Statement) -> Read:
    match statement.value:
        case EntityValue(id=value):
            shown: Ref | StringValue | DecimalValue | DateTimeValue = build_ref(atlas, value)
        case other:
            shown = other
    return Read(
        id=statement.id,
        property=build_ref(atlas, statement.property),
        value=shown,
        references=sorted(statement.references, key=lambda each: int(each[1:])),
    )


def read_entity(atlas: Atlas, entity: str) -> Entity:
    atlas.ids.check_entity(entity)
    return Entity(
        id=entity,
        label=atlas.terms.read_label(entity),
        removed=atlas.entities.is_removed(entity),
        statements=[build_read(atlas, statement) for statement in atlas.statements.list_statements(entity)],
    )


def read_history(atlas: Atlas, entity: str) -> list[Step]:
    atlas.ids.check_entity(entity)
    added = [
        (
            require_number(start),
            require_number(end) if end is not None else None,
            Statement.model_validate_json(require_text(body)),
        )
        for body, start, end in fetch_rows(
            atlas.database.connection, "SELECT body, from_seq, to_seq FROM history WHERE subject = ?", entity
        )
    ]
    labels = [
        (
            require_number(start),
            require_number(end) if end is not None else None,
            None if label is None else require_text(label),
        )
        for label, start, end in fetch_rows(
            atlas.database.connection, "SELECT label, from_seq, to_seq FROM label_history WHERE entity = ?", entity
        )
    ]
    descriptions = [
        (
            require_number(start),
            require_number(end) if end is not None else None,
            None if found is None else require_text(found),
        )
        for found, start, end in fetch_rows(
            atlas.database.connection,
            "SELECT description, from_seq, to_seq FROM description_history WHERE entity = ?",
            entity,
        )
    ]
    return [
        Step(
            seq=seq,
            at=datetime.fromisoformat(require_text(at)),
            agent=Agent.model_validate_json(require_text(agent)),
            label=next((label for start, end, label in labels if is_alive(start, end, seq)), None),
            description=next((found for start, end, found in descriptions if is_alive(start, end, seq)), None),
            statements=sorted(
                (statement for start, end, statement in added if is_alive(start, end, seq)),
                key=lambda each: int(each.id[1:]),
            ),
        )
        for seq, at, agent in [
            (require_number(seq), at, agent)
            for seq, at, agent in fetch_rows(
                atlas.database.connection, "SELECT seq, at, agent FROM change WHERE entity = ? ORDER BY seq", entity
            )
        ]
    ]


def find_parent(atlas: Atlas, entity: str) -> EntityId | None:
    for statement in atlas.statements.list_statements(entity):
        match statement:
            case Statement(property=Start.PART_OF, value=EntityValue(id=found)):
                return found
            case _:
                continue
    return None


def read_scopes(atlas: Atlas, entity: str) -> list[Scoped]:
    atlas.ids.check_entity(entity)
    seen: list[str] = []
    at: str | None = entity
    while at is not None and at not in seen and not atlas.entities.is_removed(at):
        seen.append(at)
        at = find_parent(atlas, at)
    return [
        Scoped(
            scope=scope,
            statements=[build_read(atlas, statement) for statement in atlas.statements.list_statements(scope)],
        )
        for scope in seen
    ]


def list_inside(atlas: Atlas, entity: str) -> list[EntityId]:
    return [
        require_text(found)
        for (found,) in fetch_rows(
            atlas.database.connection,
            "WITH RECURSIVE below(id) AS (SELECT ? UNION SELECT c.subject FROM below b CROSS JOIN current c "
            "ON c.property = ? AND c.value_type = 'entity' AND c.value = b.id) "
            "SELECT id FROM below WHERE id != ? ORDER BY CAST(substr(id, 2) AS INTEGER)",
            entity,
            Start.PART_OF.value,
            entity,
        )
    ]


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


def list_items(database: Path) -> list[Kept]:
    with read_atlas(open_existing_atlas(DatabaseSettings(database=database), partial(datetime.now, UTC))) as atlas:
        found = fetch_rows(
            atlas.database.connection,
            "SELECT i.id, i.range, i.name, a.file, a.version, a.start, a.stop, a.exact FROM item i "
            "JOIN stage_commit s ON s.lease = i.range AND s.stage = 'mark' "
            "JOIN mention m ON m.item = i.id JOIN annotation a ON a.id = m.annotation "
            "ORDER BY i.id, a.start, a.stop",
        )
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


def read_inventory(database: Path, location: Path) -> list[Row]:
    root = resolve_location(location)
    with read_atlas(open_atlas(DatabaseSettings(database=database), partial(datetime.now, UTC))) as atlas:
        source = atlas.places.find_source(root)
        if source is None:
            raise NotSurveyed(root)
        return [
            Row(entry=entry, reason=None if reason is None else Reason(reason))
            for _, entry, reason in atlas.places.list_files(source)
        ]


def find_candidates(database: Path, name: str) -> list[Candidate]:
    with read_atlas(open_existing_atlas(DatabaseSettings(database=database), partial(datetime.now, UTC))) as atlas:
        return atlas.search.find_candidates(name, load_settings(SearchSettings))


def apply_edits(atlas: Atlas, agent: Agent, edits: Sequence[Edits]) -> list[EntityId]:
    return atlas.editor.apply(agent, edits, datetime.now(UTC))


def write_edits(atlas: Atlas, agent: Agent, edits: Sequence[Edits]) -> list[EntityId]:
    with atlas.database.open_transaction():
        return apply_edits(atlas, agent, edits)


def write_merge(atlas: Atlas, agent: Agent, entities: frozenset[EntityId]) -> EntityId:
    with atlas.database.open_transaction():
        return atlas.merger.merge(agent, entities, datetime.now(UTC))


def rebuild(atlas: Atlas) -> None:
    with atlas.database.open_transaction():
        replay_changes(atlas)
