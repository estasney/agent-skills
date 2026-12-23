import sqlite3

from data_atlas.names import normalized
from data_atlas.records import Change, EntityId
from data_atlas.rows import rows, text
from data_atlas.vocabulary import built_in


class Duplicate(ValueError):
    def __init__(self, entity: EntityId, label: str, description: str) -> None:
        super().__init__(entity, label, description)
        self.entity = entity
        self.label = label
        self.description = description


class TermStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def tables(self) -> list[str]:
        return ["label", "label_history", "description", "description_history", "alias", "redirect"]

    def schema(self) -> str:
        return """
    CREATE TABLE IF NOT EXISTS label (entity TEXT PRIMARY KEY, label TEXT NOT NULL) STRICT;
    CREATE TABLE IF NOT EXISTS label_history (
        entity TEXT NOT NULL,
        label TEXT,
        from_seq INTEGER NOT NULL,
        to_seq INTEGER,
        PRIMARY KEY (entity, from_seq)
    ) STRICT;
    CREATE TABLE IF NOT EXISTS description (entity TEXT PRIMARY KEY, description TEXT NOT NULL, key TEXT NOT NULL) STRICT;
    CREATE INDEX IF NOT EXISTS description_key ON description (key);
    CREATE TABLE IF NOT EXISTS description_history (
        entity TEXT NOT NULL,
        description TEXT,
        from_seq INTEGER NOT NULL,
        to_seq INTEGER,
        PRIMARY KEY (entity, from_seq)
    ) STRICT;
    CREATE TABLE IF NOT EXISTS alias (entity TEXT NOT NULL, alias TEXT NOT NULL, PRIMARY KEY (entity, alias)) STRICT;
    CREATE TABLE IF NOT EXISTS redirect (entity TEXT PRIMARY KEY, target TEXT NOT NULL) STRICT;
    """

    def project(self, change: Change) -> None:
        body = change.body
        if body.set_label:
            self.connection.execute("DELETE FROM label WHERE entity = ?", (change.entity,))
            if body.label is not None:
                self.connection.execute("INSERT INTO label VALUES (?, ?)", (change.entity, body.label))
            self.connection.execute(
                "UPDATE label_history SET to_seq = ? WHERE entity = ? AND to_seq IS NULL", (change.seq, change.entity)
            )
            self.connection.execute(
                "INSERT INTO label_history VALUES (?, ?, ?, NULL)", (change.entity, body.label, change.seq)
            )
        if body.set_description:
            self.connection.execute("DELETE FROM description WHERE entity = ?", (change.entity,))
            if body.description is not None:
                self.connection.execute(
                    "INSERT INTO description VALUES (?, ?, ?)",
                    (change.entity, body.description, normalized(body.description)),
                )
            self.connection.execute(
                "UPDATE description_history SET to_seq = ? WHERE entity = ? AND to_seq IS NULL",
                (change.seq, change.entity),
            )
            self.connection.execute(
                "INSERT INTO description_history VALUES (?, ?, ?, NULL)", (change.entity, body.description, change.seq)
            )
        self.connection.executemany(
            "DELETE FROM alias WHERE entity = ? AND alias = ?", [(change.entity, each) for each in body.aliases_removed]
        )
        self.connection.executemany(
            "INSERT INTO alias VALUES (?, ?)", [(change.entity, each) for each in body.aliases_added]
        )
        if body.redirect is not None:
            self.connection.execute("INSERT INTO redirect VALUES (?, ?)", (change.entity, body.redirect))

    def names(self, entity: str) -> list[str]:
        label = self.label(entity)
        return [*([label] if label is not None else []), *self.aliases(entity)]

    def descriptions(self, entity: EntityId) -> list[str]:
        return list(
            dict.fromkeys(
                text(found)
                for (found,) in rows(
                    self.connection,
                    "SELECT description FROM description_history WHERE entity = ? AND description IS NOT NULL "
                    "ORDER BY from_seq",
                    entity,
                )
            )
        )

    def unique(self, label: str | None, description: str | None, besides: set[str]) -> None:
        if label is None or description is None:
            return
        key = normalized(label)
        for entity, found in rows(
            self.connection,
            "SELECT d.entity, l.label FROM description d JOIN label l ON l.entity = d.entity "
            "WHERE d.key = ? "
            "ORDER BY CAST(substr(d.entity, 2) AS INTEGER)",
            normalized(description),
        ):
            if text(entity) not in besides and not built_in(text(entity)) and normalized(text(found)) == key:
                raise Duplicate(text(entity), label, description)

    def label(self, entity: str) -> str | None:
        found = rows(self.connection, "SELECT label FROM label WHERE entity = ?", entity)
        return text(found[0][0]) if found else None

    def description(self, entity: str) -> str | None:
        found = rows(self.connection, "SELECT description FROM description WHERE entity = ?", entity)
        return text(found[0][0]) if found else None

    def aliases(self, entity: str) -> list[str]:
        return [
            text(alias)
            for (alias,) in rows(self.connection, "SELECT alias FROM alias WHERE entity = ? ORDER BY alias", entity)
        ]

    def redirect(self, entity: str) -> EntityId | None:
        found = rows(self.connection, "SELECT target FROM redirect WHERE entity = ?", entity)
        return text(found[0][0]) if found else None

    def redirects(self) -> list[tuple[EntityId, EntityId]]:
        return [
            (text(entity), text(target))
            for entity, target in rows(
                self.connection, "SELECT entity, target FROM redirect ORDER BY CAST(substr(entity, 2) AS INTEGER)"
            )
        ]

    def target(self, entity: str) -> EntityId:
        seen = [entity]
        while (found := self.redirect(seen[-1])) is not None and found not in seen:
            seen.append(found)
        return seen[-1]
