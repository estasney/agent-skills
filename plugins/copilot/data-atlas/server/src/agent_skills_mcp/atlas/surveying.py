import hashlib
from datetime import datetime
from pathlib import Path, PurePosixPath

from agent_skills_mcp.atlas.editing import Create, Editor, Edits, Terms, Update
from agent_skills_mcp.atlas.ids import IdStore
from agent_skills_mcp.atlas.inventory import Row, build_claim
from agent_skills_mcp.atlas.listing import ListingStore, list_entries
from agent_skills_mcp.atlas.places import Places, build_inventory_terms
from agent_skills_mcp.atlas.reading import FileReader, SurveyedFile, read_contents
from agent_skills_mcp.atlas.records import (
    Claim,
    Closed,
    EntityId,
    EntityValue,
    Statement,
    StringValue,
    build_server_agent,
)
from agent_skills_mcp.atlas.statements import StatementStore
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


class Survey(Closed):
    result: list[Row]
    unopened: list[str]


class Surveyed(Closed):
    source: EntityId | None
    files: list[SurveyedFile]


class Surveyor:
    def __init__(
        self,
        ids: IdStore,
        statements: StatementStore,
        places: Places,
        editor: Editor,
        reader: FileReader,
        listings: ListingStore,
    ) -> None:
        self.ids = ids
        self.statements = statements
        self.places = places
        self.editor = editor
        self.reader = reader
        self.listings = listings

    def survey(self, root: Path, database: Path, now: datetime) -> Survey:
        found = list_entries(root, database)
        contents = read_contents(root, found.entries)
        unopened = sorted([*found.unopened, *contents.unopened])
        run = self.ids.ensure_reference(build_server_agent(), root.as_uri())
        match found.entries, contents.read:
            case ["."], {".": data}:
                surveyed = self.survey_file(root, data, run, now)
            case ["."], _:
                surveyed = Surveyed(source=self.places.find_source(root), files=[])
            case _:
                surveyed = self.survey_folder(root, contents.read, run, now)
        self.reader.record_text(root, surveyed.files)
        self.listings.record_listing(root, list(contents.read), unopened)
        blank = set[str]() if surveyed.source is None else self.places.list_untagged(surveyed.source)
        return Survey(result=[Row(entry=entry) for entry in contents.read if entry in blank], unopened=unopened)

    def survey_file(self, root: Path, data: bytes, run: str, now: datetime) -> Surveyed:
        file = self.place_entry(
            root,
            Start.FILE,
            add_content_hash(build_entry_claims(".", run, Start.FILE), data, run),
            [build_location_claim(root, run)],
            now,
        )
        return Surveyed(source=file, files=[SurveyedFile(entity=file, entry=".", data=data)])

    def survey_folder(self, root: Path, contents: dict[str, bytes], run: str, now: datetime) -> Surveyed:
        folders = self.place_folders(root, list(contents), run, now)
        return Surveyed(source=folders[PurePosixPath(".")], files=self.place_files(root, contents, folders, run, now))

    def place_folders(self, root: Path, listed: list[str], run: str, now: datetime) -> dict[PurePosixPath, EntityId]:
        source = self.place_entry(
            root,
            Start.DIRECTORY,
            [build_claim(Start.INSTANCE_OF, build_kind_value(Start.DIRECTORY), run)],
            [build_location_claim(root, run)],
            now,
        )
        placed = {PurePosixPath("."): source}
        for folder in list_directories(listed):
            placed[folder] = self.place_entry(
                root / folder,
                Start.DIRECTORY,
                build_entry_claims(str(folder), run, Start.DIRECTORY),
                [build_part_of_claim(placed[folder.parent], run)],
                now,
            )
        return placed

    def place_files(
        self, root: Path, contents: dict[str, bytes], folders: dict[PurePosixPath, EntityId], run: str, now: datetime
    ) -> list[SurveyedFile]:
        return [
            SurveyedFile(
                entity=self.place_entry(
                    root / entry,
                    Start.FILE,
                    add_content_hash(build_entry_claims(entry, run, Start.FILE), data, run),
                    [build_part_of_claim(folders[PurePosixPath(entry).parent], run)],
                    now,
                ),
                entry=entry,
                data=data,
            )
            for entry, data in contents.items()
        ]

    def place_entry(self, path: Path, start: Start, made: list[Claim], always: list[Claim], now: datetime) -> EntityId:
        known = self.places.find_inventoried(str(path))
        first, *_ = self.editor.apply(
            build_server_agent(), self.build_entry_edits(known, path, start, made, always), now
        )
        return first

    def build_entry_edits(
        self, known: EntityId | None, path: Path, start: Start, made: list[Claim], always: list[Claim]
    ) -> list[Edits]:
        match known:
            case None:
                terms = build_inventory_terms(path, start)
                return [
                    Create(
                        label=terms["label"],
                        description=terms["description"],
                        aliases=terms["add_aliases"],
                        claims=[*made, *always],
                    )
                ]
            case entity:
                return self.build_resurvey_edits(entity, path, start, made, always)

    def build_resurvey_edits(
        self, entity: EntityId, path: Path, start: Start, made: list[Claim], always: list[Claim]
    ) -> list[Edits]:
        if self.places.read_kind(entity) == start:
            return [Update(entity=entity, add=always), *self.build_hash_edits(entity, made)]
        return [
            Update(
                entity=entity,
                add=[*made, *always],
                remove=[each.id for each in self.statements.list_statements(entity) if depends_on_kind(each)],
            ),
            Terms(entity=entity, description=build_inventory_terms(path, start)["description"]),
        ]

    def build_hash_edits(self, entity: EntityId, made: list[Claim]) -> list[Update]:
        new = [each for each in made if each.property == Start.CONTENT_HASH]
        held = [each for each in self.statements.list_statements(entity) if each.property == Start.CONTENT_HASH]
        if [each.value for each in held] == [each.value for each in new]:
            return []
        return [Update(entity=entity, add=new, remove=[each.id for each in held])]
