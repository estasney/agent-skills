import sqlite3

from agent_skills_mcp.atlas.records import Agent, Closed, EntityId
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


class IdStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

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
    CREATE TRIGGER IF NOT EXISTS reference_kept BEFORE UPDATE ON reference
        BEGIN SELECT RAISE(ABORT, 'references are append-only'); END;
    CREATE TRIGGER IF NOT EXISTS reference_never_removed BEFORE DELETE ON reference
        BEGIN SELECT RAISE(ABORT, 'references are append-only'); END;
    """

    def mint_id(self, prefix: str) -> str:
        found = fetch_rows(self.connection, "SELECT last FROM counter WHERE prefix = ?", prefix)
        last = require_number(found[0][0]) + 1 if found else 1
        self.connection.execute("INSERT OR REPLACE INTO counter VALUES (?, ?)", (prefix, last))
        return f"{prefix}{last}"

    def add_entity(self, prefix: str) -> EntityId:
        entity = self.mint_id(prefix)
        self.connection.execute("INSERT INTO entity VALUES (?)", (entity,))
        return entity

    def check_entity(self, entity: str) -> None:
        if not fetch_rows(self.connection, "SELECT 1 FROM entity WHERE id = ?", entity):
            raise UnknownEntity(entity)

    def list_entities(self) -> list[EntityId]:
        return [
            require_text(found)
            for (found,) in fetch_rows(
                self.connection, "SELECT id FROM entity ORDER BY substr(id, 1, 1), CAST(substr(id, 2) AS INTEGER)"
            )
        ]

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

    def check_reference(self, reference: str) -> None:
        if not fetch_rows(self.connection, "SELECT 1 FROM reference WHERE id = ?", reference):
            raise UnknownReference(reference)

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
