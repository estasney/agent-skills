import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Protocol

from agent_skills_mcp.atlas.records import Agent, Body, Change, Closed, EntityId
from agent_skills_mcp.atlas.rows import fetch_rows, require_number, require_text


class Reference(Closed):
    id: str
    agent: Agent
    material: str


class UnknownEntity(KeyError):
    def __init__(self, entity: str) -> None:
        super().__init__(entity)
        self.entity = entity


class UnknownReference(KeyError):
    def __init__(self, reference: str) -> None:
        super().__init__(reference)
        self.reference = reference


def read_current_time() -> datetime:
    return datetime.now(UTC)


class Projection(Protocol):
    def list_tables(self) -> list[str]: ...

    def get_schema(self) -> str: ...

    def apply_change(self, change: Change) -> None: ...


class Log:
    def __init__(self, connection: sqlite3.Connection, projections: Sequence[Projection]) -> None:
        self.connection = connection
        self.projections = projections

    def hand_out(self, change: Change) -> None:
        for projection in self.projections:
            projection.apply_change(change)

    def get_schema(self) -> str:
        return """
    CREATE TABLE IF NOT EXISTS counter (prefix TEXT PRIMARY KEY, last INTEGER NOT NULL) STRICT;
    CREATE TABLE IF NOT EXISTS entity (id TEXT PRIMARY KEY) STRICT;
    CREATE TABLE IF NOT EXISTS reference (
        id TEXT PRIMARY KEY,
        agent TEXT NOT NULL,
        material TEXT NOT NULL,
        UNIQUE (agent, material)
    ) STRICT;
    CREATE TABLE IF NOT EXISTS change (
        number INTEGER PRIMARY KEY AUTOINCREMENT,
        entity TEXT NOT NULL REFERENCES entity (id),
        seq INTEGER NOT NULL,
        agent TEXT NOT NULL,
        at TEXT NOT NULL,
        body TEXT NOT NULL,
        UNIQUE (entity, seq)
    ) STRICT;
    CREATE TRIGGER IF NOT EXISTS change_kept BEFORE UPDATE ON change BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END;
    CREATE TRIGGER IF NOT EXISTS change_never_removed BEFORE DELETE ON change
        BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END;
    CREATE TRIGGER IF NOT EXISTS reference_kept BEFORE UPDATE ON reference
        BEGIN SELECT RAISE(ABORT, 'references are append-only'); END;
    CREATE TRIGGER IF NOT EXISTS reference_never_removed BEFORE DELETE ON reference
        BEGIN SELECT RAISE(ABORT, 'references are append-only'); END;
    """

    def add_entity(self, prefix: str) -> EntityId:
        entity = self.mint_id(prefix)
        self.connection.execute("INSERT INTO entity VALUES (?)", (entity,))
        return entity

    def check_reference(self, reference: str) -> None:
        if not fetch_rows(self.connection, "SELECT 1 FROM reference WHERE id = ?", reference):
            raise UnknownReference(reference)

    def mint_id(self, prefix: str) -> str:
        found = fetch_rows(self.connection, "SELECT last FROM counter WHERE prefix = ?", prefix)
        last = require_number(found[0][0]) + 1 if found else 1
        self.connection.execute("INSERT OR REPLACE INTO counter VALUES (?, ?)", (prefix, last))
        return f"{prefix}{last}"

    def ensure_reference(self, agent: Agent, material: str) -> str:
        found = fetch_rows(
            self.connection,
            "SELECT id FROM reference WHERE agent = ? AND material = ?",
            agent.model_dump_json(),
            material,
        )
        if found:
            return require_text(found[0][0])
        made = self.mint_id("R")
        self.connection.execute("INSERT INTO reference VALUES (?, ?, ?)", (made, agent.model_dump_json(), material))
        return made

    def check_entity(self, entity: str) -> None:
        if not fetch_rows(self.connection, "SELECT 1 FROM entity WHERE id = ?", entity):
            raise UnknownEntity(entity)

    def record_change(self, agent: Agent, at: datetime, entity: EntityId, body: Body) -> None:
        seq = (
            require_number(fetch_rows(self.connection, "SELECT count(*) FROM change WHERE entity = ?", entity)[0][0])
            + 1
        )
        cursor = self.connection.execute(
            "INSERT INTO change (entity, seq, agent, at, body) VALUES (?, ?, ?, ?, ?)",
            (entity, seq, agent.model_dump_json(), at.isoformat(), body.model_dump_json()),
        )
        self.hand_out(
            Change(number=require_number(cursor.lastrowid), entity=entity, seq=seq, agent=agent, at=at, body=body)
        )

    def list_changes(self) -> list[Change]:
        return [
            Change(
                number=require_number(found),
                entity=require_text(entity),
                seq=require_number(seq),
                agent=Agent.model_validate_json(require_text(agent)),
                at=datetime.fromisoformat(require_text(at)),
                body=Body.model_validate_json(require_text(body)),
            )
            for found, entity, seq, agent, at, body in fetch_rows(
                self.connection, "SELECT number, entity, seq, agent, at, body FROM change ORDER BY number"
            )
        ]

    def list_references(self) -> list[Reference]:
        return [
            Reference(
                id=require_text(found),
                agent=Agent.model_validate_json(require_text(agent)),
                material=require_text(material),
            )
            for found, agent, material in fetch_rows(
                self.connection, "SELECT id, agent, material FROM reference ORDER BY CAST(substr(id, 2) AS INTEGER)"
            )
        ]

    def list_entities(self) -> list[EntityId]:
        return [
            require_text(found)
            for (found,) in fetch_rows(
                self.connection, "SELECT id FROM entity ORDER BY substr(id, 1, 1), CAST(substr(id, 2) AS INTEGER)"
            )
        ]
