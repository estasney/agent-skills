import sqlite3
from datetime import datetime
from decimal import Decimal

from agent_skills_mcp.atlas.records import (
    Change,
    DateTimeValue,
    DecimalValue,
    EntityId,
    EntityValue,
    Statement,
    StringValue,
)
from agent_skills_mcp.atlas.rows import fetch_rows, require_text


def encode_value(value: EntityValue | StringValue | DecimalValue | DateTimeValue) -> tuple[str, str]:
    match value:
        case EntityValue(id=entity):
            return "entity", entity
        case StringValue(value=text):
            return "string", text
        case DecimalValue(value=number):
            return "decimal", str(number)
        case DateTimeValue(value=moment):
            return "dateTime", moment.isoformat()


def decode_value(kind: str, text: str) -> EntityValue | StringValue | DecimalValue | DateTimeValue:
    match kind:
        case "entity":
            return EntityValue(id=text)
        case "string":
            return StringValue(value=text)
        case "decimal":
            return DecimalValue(value=Decimal(text))
        case _:
            return DateTimeValue(value=datetime.fromisoformat(text))


class StatementStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def list_tables(self) -> list[str]:
        return ["current", "current_reference", "history"]

    def get_schema(self) -> str:
        return """
    CREATE TABLE IF NOT EXISTS current (
        statement TEXT PRIMARY KEY,
        subject TEXT NOT NULL,
        property TEXT NOT NULL,
        value_type TEXT NOT NULL,
        value TEXT NOT NULL
    ) STRICT;
    CREATE INDEX IF NOT EXISTS current_subject ON current (subject, property);
    CREATE INDEX IF NOT EXISTS current_value ON current (property, value_type, value);
    CREATE TABLE IF NOT EXISTS current_reference (
        statement TEXT NOT NULL,
        reference TEXT NOT NULL,
        PRIMARY KEY (statement, reference)
    ) STRICT;
    CREATE TABLE IF NOT EXISTS history (
        statement TEXT PRIMARY KEY,
        body TEXT NOT NULL,
        subject TEXT NOT NULL,
        from_seq INTEGER NOT NULL,
        to_seq INTEGER
    ) STRICT;
    CREATE INDEX IF NOT EXISTS history_subject ON history (subject, from_seq);
    """

    def apply_change(self, change: Change) -> None:
        body = change.body
        for statement in body.removed:
            self.connection.execute("DELETE FROM current WHERE statement = ?", (statement,))
            self.connection.execute("DELETE FROM current_reference WHERE statement = ?", (statement,))
            self.connection.execute("UPDATE history SET to_seq = ? WHERE statement = ?", (change.seq, statement))
        for statement in body.added:
            kind, value = encode_value(statement.value)
            self.connection.execute(
                "INSERT INTO current VALUES (?, ?, ?, ?, ?)",
                (statement.id, statement.subject, statement.property, kind, value),
            )
            self.connection.executemany(
                "INSERT INTO current_reference VALUES (?, ?)",
                [(statement.id, reference) for reference in sorted(statement.references)],
            )
            self.connection.execute(
                "INSERT INTO history VALUES (?, ?, ?, ?, NULL)",
                (statement.id, statement.model_dump_json(), statement.subject, change.seq),
            )

    def has_statements(self, entity: str) -> bool:
        return bool(fetch_rows(self.connection, "SELECT 1 FROM current WHERE subject = ?", entity))

    def list_statements(self, entity: str) -> list[Statement]:
        references: dict[str, set[str]] = {}
        for statement, reference in fetch_rows(
            self.connection,
            "SELECT r.statement, r.reference FROM current_reference r JOIN current c ON c.statement = r.statement "
            "WHERE c.subject = ?",
            entity,
        ):
            references.setdefault(require_text(statement), set()).add(require_text(reference))
        return [
            Statement(
                id=require_text(statement),
                subject=entity,
                property=require_text(prop),
                value=decode_value(require_text(kind), require_text(value)),
                references=frozenset(references[require_text(statement)]),
            )
            for statement, prop, kind, value in fetch_rows(
                self.connection,
                "SELECT statement, property, value_type, value FROM current WHERE subject = ? "
                "ORDER BY CAST(substr(statement, 2) AS INTEGER)",
                entity,
            )
        ]

    def find_subjects(
        self, prop: str, value: EntityValue | StringValue | DecimalValue | DateTimeValue
    ) -> list[EntityId]:
        kind, encoded_value = encode_value(value)
        return [
            require_text(subject)
            for (subject,) in fetch_rows(
                self.connection,
                "SELECT DISTINCT subject FROM current WHERE property = ? AND value_type = ? AND value = ? "
                "ORDER BY CAST(substr(subject, 2) AS INTEGER)",
                prop,
                kind,
                encoded_value,
            )
        ]
