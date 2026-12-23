import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Protocol

from data_atlas.records import Agent, Body, Change, Closed, EntityId
from data_atlas.rows import number, rows, text


class Reference(Closed):
    id: str
    agent: Agent
    material: str


class UnknownEntity(KeyError):
    pass


class UnknownReference(KeyError):
    def __init__(self, reference: str) -> None:
        super().__init__(reference)
        self.reference = reference


def now() -> datetime:
    return datetime.now(UTC)


class Projection(Protocol):
    def tables(self) -> list[str]: ...

    def schema(self) -> str: ...

    def project(self, change: Change) -> None: ...


class Log:
    def __init__(self, connection: sqlite3.Connection, projections: Sequence[Projection]) -> None:
        self.connection = connection
        self.projections = projections

    def hand_out(self, change: Change) -> None:
        for projection in self.projections:
            projection.project(change)

    def schema(self) -> str:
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
        entity = self.mint(prefix)
        self.connection.execute("INSERT INTO entity VALUES (?)", (entity,))
        return entity

    def check_reference(self, reference: str) -> None:
        if not rows(self.connection, "SELECT 1 FROM reference WHERE id = ?", reference):
            raise UnknownReference(reference)

    def mint(self, prefix: str) -> str:
        found = rows(self.connection, "SELECT last FROM counter WHERE prefix = ?", prefix)
        last = number(found[0][0]) + 1 if found else 1
        self.connection.execute("INSERT OR REPLACE INTO counter VALUES (?, ?)", (prefix, last))
        return f"{prefix}{last}"

    def reference(self, agent: Agent, material: str) -> str:
        found = rows(
            self.connection,
            "SELECT id FROM reference WHERE agent = ? AND material = ?",
            agent.model_dump_json(),
            material,
        )
        if found:
            return text(found[0][0])
        made = self.mint("R")
        self.connection.execute("INSERT INTO reference VALUES (?, ?, ?)", (made, agent.model_dump_json(), material))
        return made

    def known(self, entity: str) -> None:
        if not rows(self.connection, "SELECT 1 FROM entity WHERE id = ?", entity):
            raise UnknownEntity(entity)

    def record(self, agent: Agent, at: datetime, entity: EntityId, body: Body) -> None:
        seq = number(rows(self.connection, "SELECT count(*) FROM change WHERE entity = ?", entity)[0][0]) + 1
        cursor = self.connection.execute(
            "INSERT INTO change (entity, seq, agent, at, body) VALUES (?, ?, ?, ?, ?)",
            (entity, seq, agent.model_dump_json(), at.isoformat(), body.model_dump_json()),
        )
        self.hand_out(Change(number=cursor.lastrowid or 0, entity=entity, seq=seq, agent=agent, at=at, body=body))

    def log(self) -> list[Change]:
        return [
            Change(
                number=number(found),
                entity=text(entity),
                seq=number(seq),
                agent=Agent.model_validate_json(text(agent)),
                at=datetime.fromisoformat(text(at)),
                body=Body.model_validate_json(text(body)),
            )
            for found, entity, seq, agent, at, body in rows(
                self.connection, "SELECT number, entity, seq, agent, at, body FROM change ORDER BY number"
            )
        ]

    def references(self) -> list[Reference]:
        return [
            Reference(id=text(found), agent=Agent.model_validate_json(text(agent)), material=text(material))
            for found, agent, material in rows(
                self.connection, "SELECT id, agent, material FROM reference ORDER BY CAST(substr(id, 2) AS INTEGER)"
            )
        ]

    def entities(self) -> list[EntityId]:
        return [
            text(found)
            for (found,) in rows(
                self.connection, "SELECT id FROM entity ORDER BY substr(id, 1, 1), CAST(substr(id, 2) AS INTEGER)"
            )
        ]
