import sqlite3
from pathlib import Path, PurePosixPath
from typing import TypedDict
from urllib.parse import unquote, urlparse

from agent_skills_mcp.atlas.entities import Entities
from agent_skills_mcp.atlas.names import normalize
from agent_skills_mcp.atlas.records import EntityId, EntityValue, StringValue
from agent_skills_mcp.atlas.rows import fetch_rows, require_text
from agent_skills_mcp.atlas.statements import StatementStore
from agent_skills_mcp.atlas.terms import TermStore
from agent_skills_mcp.atlas.vocabulary import Start


class InventoryTerms(TypedDict):
    label: str
    description: str
    add_aliases: list[str]


def build_inventory_terms(path: Path, start: Start) -> InventoryTerms:
    name = path.name
    return InventoryTerms(
        label=str(path),
        description="file in the inventory" if start == Start.FILE else "directory in the inventory",
        add_aliases=[name] if normalize(name) else [],
    )


def make_relative(top: str | None, label: str | int | None, path: str) -> str:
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

    def find_path(self, entity: str) -> Path | None:
        match fetch_rows(
            self.connection,
            "SELECT r.material, CASE c.property WHEN ? THEN c.value ELSE NULL END FROM current c "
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
            case [(str(survey), None)]:
                return Path(unquote(urlparse(survey).path))
            case _:
                return None

    def read_kind(self, entity: str) -> Start:
        return (
            Start.FILE
            if any(
                each.property == Start.INSTANCE_OF and each.value == EntityValue(id=Start.FILE)
                for each in self.statements.list_statements(entity)
            )
            else Start.DIRECTORY
        )

    def find_inventoried(self, path: str) -> EntityId | None:
        found = [
            require_text(entity)
            for (entity,) in fetch_rows(
                self.connection,
                "SELECT entity FROM label WHERE label = ? ORDER BY CAST(substr(entity, 2) AS INTEGER)",
                path,
            )
            if self.is_inventoried(require_text(entity))
        ]
        return found[0] if found else None

    def is_inventoried(self, entity: str) -> bool:
        return any(
            statement.property == Start.INSTANCE_OF
            and statement.value in (EntityValue(id=Start.FILE), EntityValue(id=Start.DIRECTORY))
            for statement in self.statements.list_statements(entity)
        )

    def list_files(self, source: str) -> list[tuple[EntityId, str, str | None]]:
        top = self.terms.read_label(source)
        found = [
            (
                require_text(entity),
                make_relative(top, label, require_text(path)),
                None if reason is None else require_text(reason),
            )
            for entity, label, path, reason in fetch_rows(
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

    def list_untagged(self, source: EntityId) -> set[str]:
        return {entry for _, entry, reason in self.list_files(source) if reason is None}

    def find_source(self, root: Path) -> EntityId | None:
        found = [
            entity
            for entity in self.statements.find_subjects(Start.LOCATION, StringValue(value=root.as_uri()))
            if not self.entities.is_removed(entity)
        ]
        return found[0] if found else None

    def list_file_versions(self) -> list[tuple[EntityId, str]]:
        return [
            (require_text(file), require_text(version))
            for file, version, _ in fetch_rows(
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
