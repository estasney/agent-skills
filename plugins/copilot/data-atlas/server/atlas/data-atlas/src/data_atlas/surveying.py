import hashlib
from pathlib import Path, PurePosixPath

from data_atlas.editing import Create, Editor, Edits, Terms, Update
from data_atlas.inventory import Row, claim
from data_atlas.listing import ListingStore, entries
from data_atlas.log import Log
from data_atlas.places import Places, inventory_terms
from data_atlas.reading import FileReader, content
from data_atlas.records import Claim, EntityId, EntityValue, Statement, StringValue, server_agent
from data_atlas.statements import StatementStore
from data_atlas.vocabulary import Start


def kind(start: Start) -> EntityValue:
    return EntityValue(id=start.value)


def part_of(parent: EntityId, run: str) -> Claim:
    return claim(Start.PART_OF, EntityValue(id=parent), run)


def entry_claims(entry: str, run: str, start: Start) -> list[Claim]:
    return [claim(Start.INSTANCE_OF, kind(start), run), claim(Start.PATH, StringValue(value=entry), run)]


def described(claims: list[Claim], data: bytes, run: str) -> list[Claim]:
    return [*claims, claim(Start.CONTENT_HASH, StringValue(value=hashlib.sha256(data).hexdigest()), run)]


def of_kind(statement: Statement) -> bool:
    match statement:
        case Statement(property=Start.INSTANCE_OF, value=EntityValue(id=Start.FILE | Start.DIRECTORY)):
            return True
        case Statement(property=Start.CONTENT_HASH):
            return True
        case _:
            return False


def directories(listed: list[str]) -> list[PurePosixPath]:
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
        listed = entries(root, database)
        run = self.log.reference(server_agent(), root.as_uri())
        blank = self.places.untagged(self.write(root, listed, run))
        self.listings.record_listing(root, listed)
        return [Row(entry=entry) for entry in listed if entry in blank]

    def write(self, root: Path, listed: list[str], run: str) -> EntityId:
        located = claim(Start.LOCATION, StringValue(value=root.as_uri()), run)
        read = {entry: content(root / entry) for entry in listed}
        if listed == ["."]:
            file = self.placed(
                root, ".", Start.FILE, [*described(entry_claims(".", run, Start.FILE), read["."], run)], [located]
            )
            self.reader.record_text(root, [(file, ".", read["."])])
            return file
        source = self.placed(
            root, ".", Start.DIRECTORY, [claim(Start.INSTANCE_OF, kind(Start.DIRECTORY), run)], [located]
        )
        made: dict[PurePosixPath, EntityId] = {PurePosixPath("."): source}
        for folder in directories(listed):
            made[folder] = self.placed(
                root,
                str(folder),
                Start.DIRECTORY,
                entry_claims(str(folder), run, Start.DIRECTORY),
                [part_of(made[folder.parent], run)],
            )
        self.reader.record_text(
            root,
            [
                (
                    self.placed(
                        root,
                        entry,
                        Start.FILE,
                        described(entry_claims(entry, run, Start.FILE), read[entry], run),
                        [part_of(made[PurePosixPath(entry).parent], run)],
                    ),
                    entry,
                    read[entry],
                )
                for entry in listed
            ],
        )
        return source

    def placed(self, root: Path, entry: str, start: Start, made: list[Claim], always: list[Claim]) -> EntityId:
        match self.places.inventoried_at(str(root / entry)):
            case None:
                terms = inventory_terms(root / entry, start)
                [entity] = self.editor.apply(
                    server_agent(),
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
                self.editor.apply(server_agent(), self.seen_again(found, root / entry, start, made, always))
                return found

    def seen_again(
        self, entity: EntityId, path: Path, start: Start, made: list[Claim], always: list[Claim]
    ) -> list[Edits]:
        if self.places.kind(entity) == start:
            return [Update(entity=entity, add=always), *self.reread(entity, made)]
        return [
            Update(
                entity=entity,
                add=[*made, *always],
                remove=[each.id for each in self.statements.statements(entity) if of_kind(each)],
            ),
            Terms(entity=entity, description=inventory_terms(path, start)["description"]),
        ]

    def reread(self, entity: EntityId, made: list[Claim]) -> list[Update]:
        new = [each for each in made if each.property == Start.CONTENT_HASH]
        held = [each for each in self.statements.statements(entity) if each.property == Start.CONTENT_HASH]
        if [each.value for each in held] == [each.value for each in new]:
            return []
        return [Update(entity=entity, add=new, remove=[each.id for each in held])]
