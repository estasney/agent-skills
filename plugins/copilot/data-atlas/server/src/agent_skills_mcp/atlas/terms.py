import sqlite3

from agent_skills_mcp.atlas.names import normalize
from agent_skills_mcp.atlas.records import Change, EntityId
from agent_skills_mcp.atlas.rows import fetch_rows, require_text


class TermStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def list_tables(self) -> list[str]:
        return ["label", "label_history", "description", "description_history", "alias", "redirect"]

    def get_schema(self) -> str:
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

    def apply_change(self, change: Change) -> None:
        body = change.body
        if body.set_label:
            self.set_label(change.entity, change.seq, body.label)
        if body.set_description:
            self.set_description(change.entity, change.seq, body.description)
        self.change_aliases(change.entity, body.aliases_removed, body.aliases_added)
        if body.redirect is not None:
            self.add_redirect(change.entity, body.redirect)

    def set_label(self, entity: EntityId, seq: int, label: str | None) -> None:
        self.connection.execute("DELETE FROM label WHERE entity = ?", (entity,))
        if label is not None:
            self.connection.execute("INSERT INTO label VALUES (?, ?)", (entity, label))
        self.connection.execute(
            "UPDATE label_history SET to_seq = ? WHERE entity = ? AND to_seq IS NULL", (seq, entity)
        )
        self.connection.execute("INSERT INTO label_history VALUES (?, ?, ?, NULL)", (entity, label, seq))

    def set_description(self, entity: EntityId, seq: int, description: str | None) -> None:
        self.connection.execute("DELETE FROM description WHERE entity = ?", (entity,))
        if description is not None:
            self.connection.execute(
                "INSERT INTO description VALUES (?, ?, ?)", (entity, description, normalize(description))
            )
        self.connection.execute(
            "UPDATE description_history SET to_seq = ? WHERE entity = ? AND to_seq IS NULL", (seq, entity)
        )
        self.connection.execute("INSERT INTO description_history VALUES (?, ?, ?, NULL)", (entity, description, seq))

    def change_aliases(self, entity: EntityId, removed: list[str], added: list[str]) -> None:
        self.connection.executemany(
            "DELETE FROM alias WHERE entity = ? AND alias = ?", [(entity, each) for each in removed]
        )
        self.connection.executemany("INSERT INTO alias VALUES (?, ?)", [(entity, each) for each in added])

    def add_redirect(self, entity: EntityId, target: EntityId) -> None:
        self.connection.execute("INSERT INTO redirect VALUES (?, ?)", (entity, target))

    def list_names(self, entity: str) -> list[str]:
        label = self.read_label(entity)
        return [*([label] if label is not None else []), *self.list_aliases(entity)]

    def list_descriptions(self, entity: EntityId) -> list[str]:
        return list(
            dict.fromkeys(
                require_text(found)
                for (found,) in fetch_rows(
                    self.connection,
                    "SELECT description FROM description_history WHERE entity = ? AND description IS NOT NULL "
                    "ORDER BY from_seq",
                    entity,
                )
            )
        )

    def list_described(self, description: str) -> list[tuple[EntityId, str]]:
        return [
            (require_text(entity), require_text(label))
            for entity, label in fetch_rows(
                self.connection,
                "SELECT d.entity, l.label FROM description d JOIN label l ON l.entity = d.entity "
                "WHERE d.key = ? ORDER BY CAST(substr(d.entity, 2) AS INTEGER)",
                normalize(description),
            )
        ]

    def read_label(self, entity: str) -> str | None:
        found = fetch_rows(self.connection, "SELECT label FROM label WHERE entity = ?", entity)
        return require_text(found[0][0]) if found else None

    def read_description(self, entity: str) -> str | None:
        found = fetch_rows(self.connection, "SELECT description FROM description WHERE entity = ?", entity)
        return require_text(found[0][0]) if found else None

    def list_aliases(self, entity: str) -> list[str]:
        return [
            require_text(alias)
            for (alias,) in fetch_rows(
                self.connection, "SELECT alias FROM alias WHERE entity = ? ORDER BY alias", entity
            )
        ]

    def read_redirect(self, entity: str) -> EntityId | None:
        found = fetch_rows(self.connection, "SELECT target FROM redirect WHERE entity = ?", entity)
        return require_text(found[0][0]) if found else None

    def list_redirects(self) -> list[tuple[EntityId, EntityId]]:
        return [
            (require_text(entity), require_text(target))
            for entity, target in fetch_rows(
                self.connection, "SELECT entity, target FROM redirect ORDER BY CAST(substr(entity, 2) AS INTEGER)"
            )
        ]

    def follow_redirects(self, entity: str) -> EntityId:
        seen = [entity]
        while (found := self.read_redirect(seen[-1])) is not None and found not in seen:
            seen.append(found)
        return seen[-1]
