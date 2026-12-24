from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path

from sqlalchemy import Connection, Nullable, Row, bindparam, case, delete, insert, select, update
from sqlalchemy.dialects import sqlite

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.database.rows import execute_each, return_each
from agent_skills_mcp.atlas.entities.history import append_changes
from agent_skills_mcp.atlas.entities.names import add_names, create_entities, find_same_terms, normalize
from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.inventory.disk import Content, find_state, read_file
from agent_skills_mcp.atlas.inventory.listing import Entries, list_entries
from agent_skills_mcp.atlas.inventory.tags import list_untagged
from agent_skills_mcp.atlas.models import inventory
from agent_skills_mcp.atlas.models.changes import Agent, Created, KindChanged, Rehashed
from agent_skills_mcp.atlas.models.extraction import Stage
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.models.inventory import Kind, Reason, State
from agent_skills_mcp.atlas.queries.locations import build_location_condition
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.problems import format_value

type Known = Row[int, str, Kind, Reason | None, State | None, str | None]


def survey_location(
    connection: Connection, agent: Agent, settings: Settings, location: Path, now: datetime
) -> inventory.Survey:
    entries = list_entries(location, settings.database)
    contents, closed = read_files(entries.files)
    kinds = list_kinds(location, entries, contents)
    unopened = sorted([*entries.unopened, *closed])

    known = read_known(connection, location)
    new = {path: kind for path, kind in kinds.items() if path not in known}
    changed = {path: kind for path, kind in kinds.items() if path in known and known[path].kind != kind}

    refuse_taken_paths(connection, {**new, **changed})
    entities = {
        **{path: row.entity for path, row in known.items()},
        **create_entries(connection, agent, new, now),
    }
    versions = store_versions(
        connection, {entities[path]: content for path, content in contents.items()}, settings.range_max
    )
    store_files(connection, kinds, entities, versions)
    record_rehashes(connection, agent, contents, known, now)
    record_kind_changes(connection, agent, changed, known, now)
    set_states(connection, [row for path, row in known.items() if path not in kinds], entries, unopened)
    record_survey(connection, location, unopened)

    return inventory.Survey(
        result=[inventory.Row(entry=entry) for entry in list_untagged(connection, location)],
        unopened=[path.relative_to(location).as_posix() for path in unopened],
    )


def read_files(paths: Sequence[Path]) -> tuple[dict[Path, Content], list[Path]]:
    contents: dict[Path, Content] = {}
    closed: list[Path] = []
    for path in paths:
        match read_file(path):
            case Content() as content:
                contents[path] = content
            case State.UNREADABLE:
                closed.append(path)
            case State.MISSING:
                pass
    return contents, closed


def list_kinds(location: Path, entries: Entries, contents: Mapping[Path, Content]) -> dict[Path, Kind]:
    files = dict.fromkeys(contents, Kind.FILE)
    if entries.files == [location]:
        return files
    folders = {
        folder
        for parent in {path.parent for path in contents}
        for folder in (parent, *parent.parents)
        if folder.is_relative_to(location)
    }
    ordered = sorted({location, *folders}, key=lambda each: (len(each.parts), each))
    return {**dict.fromkeys(ordered, Kind.DIRECTORY), **files}


def read_known(connection: Connection, location: Path) -> dict[Path, Known]:
    return {
        Path(row.path): row
        for row in connection.execute(
            select(
                orm.File.entity,
                orm.File.path,
                orm.File.kind,
                orm.File.reason,
                orm.File.state,
                Nullable(orm.Version.hash),
            )
            .outerjoin(orm.Version, orm.Version.id == orm.File.version)
            .where(build_location_condition(location))
        )
    }


def build_terms(path: Path, kind: Kind) -> Created:
    return Created(label=str(path), description=f"{kind} in the inventory")


def refuse_taken_paths(connection: Connection, kinds: Mapping[Path, Kind]) -> None:
    same = find_same_terms(connection, [build_terms(path, kind) for path, kind in kinds.items()])
    files = set(
        connection.scalars(
            select(orm.File.entity).where(orm.File.entity.in_(build_set("entities", list[int]))),
            {"entities": [entity for holders in same.values() for entity in holders]},
        )
    )
    for terms, holders in same.items():
        if others := set(holders) - files:
            held = Letter.ENTITY.format_id(min(others))
            raise Refusal(
                "location",
                f"{held} already has the label {format_value(terms.label)} and the description "
                f"{format_value(terms.description)}, which the inventory gives to that path",
                f"this location again after edit_entity gives {held} another label or description. "
                "Or use a location without that path",
            )


def create_entries(connection: Connection, agent: Agent, kinds: Mapping[Path, Kind], now: datetime) -> dict[Path, int]:
    made = create_entities(connection, agent, [build_terms(path, kind) for path, kind in kinds.items()], now)
    entities = {Path(terms.label): entity for terms, entity in made.items()}
    add_names(
        connection, agent, {entity: [path.name] for path, entity in entities.items() if normalize(path.name)}, now
    )
    return entities


def store_versions(connection: Connection, contents: Mapping[int, Content], range_max: int) -> dict[int, int]:
    held = {
        (file, found, is_text): version
        for version, file, found, is_text in connection.execute(
            select(orm.Version.id, orm.Version.file, orm.Version.hash, orm.Version.is_text).where(
                orm.Version.file.in_(build_set("files", list[int]))
            ),
            {"files": list(contents)},
        )
    }
    keys = {file: (file, content.hash, content.text is not None) for file, content in contents.items()}
    made = {
        file: version
        for version, file in return_each(
            connection,
            insert(orm.Version).returning(orm.Version.id, orm.Version.file),
            [
                {"file": file, "hash": found, "is_text": is_text}
                for file, found, is_text in keys.values()
                if (file, found, is_text) not in held
            ],
        )
    }
    execute_each(
        connection,
        insert(orm.Chunk),
        [
            {"version": version, "start": start, "stop": stop, "stage": Stage.MARK}
            for file, version in made.items()
            if (text := contents[file].text) is not None
            for start, stop in split_text(text, range_max)
        ],
    )
    return {file: made[file] if file in made else held[key] for file, key in keys.items()}


def split_text(whole: str, size: int) -> list[tuple[int, int]]:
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


def store_files(
    connection: Connection,
    kinds: Mapping[Path, Kind],
    entities: Mapping[Path, int],
    versions: Mapping[int, int],
) -> None:
    sent = sqlite.insert(orm.File)
    execute_each(
        connection,
        sent.on_conflict_do_update(
            index_elements=[orm.File.entity],
            set_={
                "kind": sent.excluded.kind,
                "version": sent.excluded.version,
                "reason": case((orm.File.kind == sent.excluded.kind, orm.File.reason)),
                "state": sent.excluded.state,
            },
        ),
        [
            {
                "entity": entities[path],
                "path": str(path),
                "kind": kind,
                "version": versions.get(entities[path]),
                "reason": None,
                "state": State.LISTED if kind == Kind.FILE else None,
            }
            for path, kind in kinds.items()
        ],
    )


def record_rehashes(
    connection: Connection, agent: Agent, contents: Mapping[Path, Content], known: Mapping[Path, Known], now: datetime
) -> None:
    append_changes(
        connection,
        agent,
        now,
        [
            (known[path].entity, Rehashed(before=before, after=content.hash))
            for path, content in contents.items()
            if path in known and (before := known[path].hash) is not None and before != content.hash
        ],
    )


def record_kind_changes(
    connection: Connection, agent: Agent, changed: Mapping[Path, Kind], known: Mapping[Path, Known], now: datetime
) -> None:
    terms = {path: build_terms(path, kind).description for path, kind in changed.items()}
    execute_each(
        connection,
        update(orm.Entity)
        .where(orm.Entity.id == bindparam("changed"))
        .values(description=bindparam("told"), description_key=bindparam("told_key")),
        [
            {"changed": known[path].entity, "told": description, "told_key": normalize(description)}
            for path, description in terms.items()
        ],
    )
    append_changes(
        connection,
        agent,
        now,
        [
            (known[path].entity, KindChanged(before=known[path].kind, after=kind, reason=known[path].reason))
            for path, kind in changed.items()
        ],
    )


def set_states(connection: Connection, unread: Sequence[Known], entries: Entries, unopened: Sequence[Path]) -> None:
    passed_over = {
        Path(row.path): row
        for row in unread
        if row.kind == Kind.FILE and entries.repositories.isdisjoint(Path(row.path).parents)
    }
    closed = set(unopened)
    execute_each(
        connection,
        update(orm.File).where(orm.File.entity == bindparam("passed_over")).values(state=bindparam("found")),
        [
            {
                "passed_over": row.entity,
                "found": find_state(path) if closed.isdisjoint((path, *path.parents)) else State.UNREADABLE,
            }
            for path, row in passed_over.items()
        ],
    )


def record_survey(connection: Connection, location: Path, unopened: Sequence[Path]) -> None:
    connection.execute(insert(orm.Survey).prefix_with("OR IGNORE").values(location=str(location)))
    connection.execute(delete(orm.Unopened).where(orm.Unopened.location == str(location)))
    execute_each(
        connection,
        insert(orm.Unopened),
        [{"location": str(location), "path": str(path)} for path in unopened],
    )
