import sqlite3

from data_atlas.records import Change, EntityId
from data_atlas.rows import number, rows, text


class MentionStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def tables(self) -> list[str]:
        return ["entity_mention"]

    def schema(self) -> str:
        return """
    CREATE TABLE IF NOT EXISTS entity_mention (annotation INTEGER PRIMARY KEY, entity TEXT NOT NULL) STRICT;
    CREATE INDEX IF NOT EXISTS entity_mention_entity ON entity_mention (entity);
    """

    def project(self, change: Change) -> None:
        body = change.body
        self.connection.executemany(
            "DELETE FROM entity_mention WHERE annotation = ? AND entity = ?",
            [(each, change.entity) for each in body.mentions_removed],
        )
        self.connection.executemany(
            "INSERT INTO entity_mention VALUES (?, ?)", [(each, change.entity) for each in body.mentions_added]
        )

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
