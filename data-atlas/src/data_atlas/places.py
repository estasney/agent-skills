import sqlite3
from pathlib import Path, PurePosixPath
from typing import TypedDict
from urllib.parse import unquote, urlparse

from data_atlas.entities import Entities
from data_atlas.names import normalized
from data_atlas.records import EntityId, EntityValue, StringValue
from data_atlas.rows import rows, text
from data_atlas.statements import StatementStore
from data_atlas.terms import TermStore
from data_atlas.vocabulary import Start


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


class Places:
    def __init__(
        self, connection: sqlite3.Connection, statements: StatementStore, terms: TermStore, entities: Entities
    ) -> None:
        self.connection = connection
        self.statements = statements
        self.terms = terms
        self.entities = entities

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
                for each in self.statements.statements(entity)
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
            for statement in self.statements.statements(entity)
        )

    def files(self, source: str) -> list[tuple[EntityId, str, str | None]]:
        top = self.terms.label(source)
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

    def untagged(self, source: EntityId) -> set[str]:
        return {entry for _, entry, reason in self.files(source) if reason is None}

    def source_of(self, root: Path) -> EntityId | None:
        found = [
            entity
            for entity in self.statements.with_value(Start.LOCATION, StringValue(value=root.as_uri()))
            if not self.entities.removed(entity)
        ]
        return found[0] if found else None

    def inventory_files(self) -> list[tuple[EntityId, str]]:
        return [
            (text(file), text(version))
            for file, version, _ in rows(
                self.connection,
                "SELECT k.subject, h.value, max(CAST(substr(h.statement, 2) AS INTEGER)) FROM current k JOIN current h ON h.subject = k.subject "
                "AND h.property = ? AND h.value_type = 'string' "
                "WHERE k.property = ? AND k.value_type = 'entity' AND k.value = ? "
                "GROUP BY k.subject ORDER BY CAST(substr(k.subject, 2) AS INTEGER)",
                Start.CONTENT_HASH.value,
                Start.INSTANCE_OF.value,
                Start.FILE.value,
            )
        ]
