import hashlib
from datetime import datetime
from itertools import groupby
from pathlib import Path, PurePosixPath

from sqlalchemy import Connection

from agent_skills_mcp.atlas.drafting import apply_edits
from agent_skills_mcp.atlas.editing import Create, Edits, Terms, Update
from agent_skills_mcp.atlas.ids import ensure_references
from agent_skills_mcp.atlas.inventory import Row, build_claim
from agent_skills_mcp.atlas.listing import list_entries, record_listing
from agent_skills_mcp.atlas.places import build_inventory_terms, find_inventoried, find_source, list_untagged, read_kind
from agent_skills_mcp.atlas.reading import SurveyedFile, read_contents, record_text
from agent_skills_mcp.atlas.records import (
    Claim,
    Closed,
    EntityId,
    EntityValue,
    Statement,
    StringValue,
    build_server_agent,
)
from agent_skills_mcp.atlas.statements import list_statements
from agent_skills_mcp.atlas.vocabulary import Start


def build_kind_value(start: Start) -> EntityValue:
    return EntityValue(id=start.value)


def build_part_of_claim(parent: EntityId, run: str) -> Claim:
    return build_claim(Start.PART_OF, EntityValue(id=parent), run)


def build_location_claim(root: Path, run: str) -> Claim:
    return build_claim(Start.LOCATION, StringValue(value=root.as_uri()), run)


def build_entry_claims(entry: str, run: str, start: Start) -> list[Claim]:
    return [
        build_claim(Start.INSTANCE_OF, build_kind_value(start), run),
        build_claim(Start.PATH, StringValue(value=entry), run),
    ]


def add_content_hash(claims: list[Claim], data: bytes, run: str) -> list[Claim]:
    return [*claims, build_claim(Start.CONTENT_HASH, StringValue(value=hashlib.sha256(data).hexdigest()), run)]


def depends_on_kind(statement: Statement) -> bool:
    match statement:
        case Statement(property=Start.INSTANCE_OF, value=EntityValue(id=Start.FILE | Start.DIRECTORY)):
            return True
        case Statement(property=Start.CONTENT_HASH):
            return True
        case _:
            return False


def list_directories(listed: list[str]) -> list[PurePosixPath]:
    return sorted(
        {parent for entry in listed for parent in PurePosixPath(entry).parents if parent != PurePosixPath(".")},
        key=lambda each: (len(each.parts), each),
    )


class Entry(Closed):
    path: Path
    start: Start
    made: list[Claim]
    always: list[Claim]


class Survey(Closed):
    result: list[Row]
    unopened: list[str]


class Surveyed(Closed):
    source: EntityId | None
    files: list[SurveyedFile]


def survey_location(connection: Connection, root: Path, database: Path, now: datetime) -> Survey:
    found = list_entries(root, database)
    contents = read_contents(root, found.entries)
    unopened = sorted([*found.unopened, *contents.unopened])
    [run] = ensure_references(connection, build_server_agent(), [root.as_uri()]).values()
    match found.entries, contents.read:
        case ["."], {".": data}:
            surveyed = survey_file(connection, root, data, run, now)
        case ["."], _:
            surveyed = Surveyed(source=find_source(connection, root), files=[])
        case _:
            surveyed = survey_folder(connection, root, contents.read, run, now)
    record_text(connection, root, surveyed.files)
    record_listing(connection, root, list(contents.read), unopened)
    blank = set[str]() if surveyed.source is None else list_untagged(connection, surveyed.source)
    return Survey(result=[Row(entry=entry) for entry in contents.read if entry in blank], unopened=unopened)


def survey_file(connection: Connection, root: Path, data: bytes, run: str, now: datetime) -> Surveyed:
    [file] = place_entries(
        connection,
        [
            Entry(
                path=root,
                start=Start.FILE,
                made=add_content_hash(build_entry_claims(".", run, Start.FILE), data, run),
                always=[build_location_claim(root, run)],
            )
        ],
        now,
    )
    return Surveyed(source=file, files=[SurveyedFile(entity=file, entry=".", data=data)])


def survey_folder(connection: Connection, root: Path, contents: dict[str, bytes], run: str, now: datetime) -> Surveyed:
    folders = place_folders(connection, root, list(contents), run, now)
    return Surveyed(
        source=folders[PurePosixPath(".")], files=place_files(connection, root, contents, folders, run, now)
    )


def place_folders(
    connection: Connection, root: Path, listed: list[str], run: str, now: datetime
) -> dict[PurePosixPath, EntityId]:
    [source] = place_entries(
        connection,
        [
            Entry(
                path=root,
                start=Start.DIRECTORY,
                made=[build_claim(Start.INSTANCE_OF, build_kind_value(Start.DIRECTORY), run)],
                always=[build_location_claim(root, run)],
            )
        ],
        now,
    )
    placed = {PurePosixPath("."): source}
    for _, group in groupby(list_directories(listed), key=lambda each: len(each.parts)):
        folders = list(group)
        entries = [
            Entry(
                path=root / folder,
                start=Start.DIRECTORY,
                made=build_entry_claims(str(folder), run, Start.DIRECTORY),
                always=[build_part_of_claim(placed[folder.parent], run)],
            )
            for folder in folders
        ]
        placed.update(zip(folders, place_entries(connection, entries, now), strict=True))
    return placed


def place_files(
    connection: Connection,
    root: Path,
    contents: dict[str, bytes],
    folders: dict[PurePosixPath, EntityId],
    run: str,
    now: datetime,
) -> list[SurveyedFile]:
    entries = [
        Entry(
            path=root / entry,
            start=Start.FILE,
            made=add_content_hash(build_entry_claims(entry, run, Start.FILE), data, run),
            always=[build_part_of_claim(folders[PurePosixPath(entry).parent], run)],
        )
        for entry, data in contents.items()
    ]
    return [
        SurveyedFile(entity=entity, entry=entry, data=data)
        for entity, (entry, data) in zip(place_entries(connection, entries, now), contents.items(), strict=True)
    ]


def place_entries(connection: Connection, entries: list[Entry], now: datetime) -> list[EntityId]:
    known = find_inventoried(connection, [str(each.path) for each in entries])
    statements = list_statements(connection, known.values())
    edits = [
        (each.path, edit) for each in entries for edit in build_entry_edits(each, known.get(str(each.path)), statements)
    ]
    touched = apply_edits(connection, build_server_agent(), [edit for _, edit in edits], now)
    placed = {path: entity for (path, _), entity in zip(edits, touched, strict=True)}
    return [placed[each.path] for each in entries]


def build_entry_edits(entry: Entry, known: EntityId | None, statements: dict[EntityId, list[Statement]]) -> list[Edits]:
    match known:
        case None:
            terms = build_inventory_terms(entry.path, entry.start)
            return [
                Create(
                    label=terms["label"],
                    description=terms["description"],
                    aliases=terms["add_aliases"],
                    claims=[*entry.made, *entry.always],
                )
            ]
        case entity:
            return build_resurvey_edits(entry, entity, statements[entity])


def build_resurvey_edits(entry: Entry, entity: EntityId, statements: list[Statement]) -> list[Edits]:
    if read_kind(statements) == entry.start:
        return [Update(entity=entity, add=entry.always), *build_hash_edits(entity, entry.made, statements)]
    return [
        Update(
            entity=entity,
            add=[*entry.made, *entry.always],
            remove=[each.id for each in statements if depends_on_kind(each)],
        ),
        Terms(entity=entity, description=build_inventory_terms(entry.path, entry.start)["description"]),
    ]


def build_hash_edits(entity: EntityId, made: list[Claim], statements: list[Statement]) -> list[Update]:
    new = [each for each in made if each.property == Start.CONTENT_HASH]
    held = [each for each in statements if each.property == Start.CONTENT_HASH]
    if [each.value for each in held] == [each.value for each in new]:
        return []
    return [Update(entity=entity, add=new, remove=[each.id for each in held])]
