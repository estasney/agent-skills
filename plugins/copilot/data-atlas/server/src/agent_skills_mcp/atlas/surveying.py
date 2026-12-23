import hashlib
from pathlib import Path, PurePosixPath

from agent_skills_mcp.atlas.editing import Create, Editor, Edits, Terms, Update
from agent_skills_mcp.atlas.inventory import Row, build_claim
from agent_skills_mcp.atlas.listing import ListingStore, list_entries
from agent_skills_mcp.atlas.log import Log
from agent_skills_mcp.atlas.places import Places, build_inventory_terms
from agent_skills_mcp.atlas.reading import FileReader, read_content
from agent_skills_mcp.atlas.records import Claim, EntityId, EntityValue, Statement, StringValue, build_server_agent
from agent_skills_mcp.atlas.statements import StatementStore
from agent_skills_mcp.atlas.vocabulary import Start


def build_kind_value(start: Start) -> EntityValue:
    return EntityValue(id=start.value)


def build_part_of_claim(parent: EntityId, run: str) -> Claim:
    return build_claim(Start.PART_OF, EntityValue(id=parent), run)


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


class Surveyor:
    def __init__(
        self,
        log: Log,
        statements: StatementStore,
        places: Places,
        editor: Editor,
        reader: FileReader,
        listings: ListingStore,
    ) -> None:
        self.log = log
        self.statements = statements
        self.places = places
        self.editor = editor
        self.reader = reader
        self.listings = listings

    def survey(self, root: Path, database: Path) -> list[Row]:
        listed = list_entries(root, database)
        run = self.log.ensure_reference(build_server_agent(), root.as_uri())
        blank = self.places.list_untagged(self.write_survey(root, listed, run))
        self.listings.record_listing(root, listed)
        return [Row(entry=entry) for entry in listed if entry in blank]

    def write_survey(self, root: Path, listed: list[str], run: str) -> EntityId:
        located = build_claim(Start.LOCATION, StringValue(value=root.as_uri()), run)
        read = {entry: read_content(root / entry) for entry in listed}
        if listed == ["."]:
            file = self.place_entry(
                root,
                ".",
                Start.FILE,
                [*add_content_hash(build_entry_claims(".", run, Start.FILE), read["."], run)],
                [located],
            )
            self.reader.record_text(root, [(file, ".", read["."])])
            return file
        source = self.place_entry(
            root,
            ".",
            Start.DIRECTORY,
            [build_claim(Start.INSTANCE_OF, build_kind_value(Start.DIRECTORY), run)],
            [located],
        )
        made: dict[PurePosixPath, EntityId] = {PurePosixPath("."): source}
        for folder in list_directories(listed):
            made[folder] = self.place_entry(
                root,
                str(folder),
                Start.DIRECTORY,
                build_entry_claims(str(folder), run, Start.DIRECTORY),
                [build_part_of_claim(made[folder.parent], run)],
            )
        self.reader.record_text(
            root,
            [
                (
                    self.place_entry(
                        root,
                        entry,
                        Start.FILE,
                        add_content_hash(build_entry_claims(entry, run, Start.FILE), read[entry], run),
                        [build_part_of_claim(made[PurePosixPath(entry).parent], run)],
                    ),
                    entry,
                    read[entry],
                )
                for entry in listed
            ],
        )
        return source

    def place_entry(self, root: Path, entry: str, start: Start, made: list[Claim], always: list[Claim]) -> EntityId:
        match self.places.find_inventoried(str(root / entry)):
            case None:
                terms = build_inventory_terms(root / entry, start)
                [entity] = self.editor.apply(
                    build_server_agent(),
                    [
                        Create(
                            label=terms["label"],
                            description=terms["description"],
                            aliases=terms["add_aliases"],
                            claims=[*made, *always],
                        )
                    ],
                )
                return entity
            case found:
                self.editor.apply(
                    build_server_agent(), self.build_resurvey_edits(found, root / entry, start, made, always)
                )
                return found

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
