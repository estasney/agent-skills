import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Protocol

from agent_skills_mcp.atlas.records import Agent, Body, Change, EntityId
from agent_skills_mcp.atlas.rows import fetch_rows, require_number, require_text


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
    """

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
