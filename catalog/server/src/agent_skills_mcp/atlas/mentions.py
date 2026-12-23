import sqlite3

from agent_skills_mcp.atlas.records import Change, EntityId
from agent_skills_mcp.atlas.rows import fetch_rows, require_number, require_text


class MentionStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def list_tables(self) -> list[str]:
        return ["entity_mention"]

    def get_schema(self) -> str:
        return """
    CREATE TABLE IF NOT EXISTS entity_mention (annotation INTEGER PRIMARY KEY, entity TEXT NOT NULL) STRICT;
    CREATE INDEX IF NOT EXISTS entity_mention_entity ON entity_mention (entity);
    """

    def apply_change(self, change: Change) -> None:
        body = change.body
        self.connection.executemany(
            "DELETE FROM entity_mention WHERE annotation = ? AND entity = ?",
            [(each, change.entity) for each in body.mentions_removed],
        )
        self.connection.executemany(
            "INSERT INTO entity_mention VALUES (?, ?)", [(each, change.entity) for each in body.mentions_added]
        )

    def list_annotations(self, entity: str) -> list[int]:
        return [
            require_number(found)
            for (found,) in fetch_rows(
                self.connection, "SELECT annotation FROM entity_mention WHERE entity = ? ORDER BY annotation", entity
            )
        ]

    def find_holders(self, annotations: list[int]) -> dict[EntityId, list[int]]:
        held: dict[EntityId, list[int]] = {}
        for annotation in annotations:
            for (entity,) in fetch_rows(
                self.connection, "SELECT entity FROM entity_mention WHERE annotation = ?", annotation
            ):
                held.setdefault(require_text(entity), []).append(annotation)
        return held
