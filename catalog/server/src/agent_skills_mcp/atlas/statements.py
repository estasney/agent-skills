from datetime import datetime
from decimal import Decimal
from functools import cache

from sqlalchemy import Connection, Select, bindparam, delete, exists, insert, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.records import (
    Change,
    DateTimeValue,
    DecimalValue,
    EntityId,
    EntityValue,
    Statement,
    StringValue,
)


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


def remove_statement(connection: Connection, statement: str, seq: int) -> None:
    connection.execute(delete(orm.Current).where(orm.Current.statement == statement))
    connection.execute(delete(orm.CurrentReference).where(orm.CurrentReference.statement == statement))
    connection.execute(update(orm.History).where(orm.History.statement == statement).values(to_seq=seq))


def add_statement(connection: Connection, statement: Statement, seq: int) -> None:
    kind, value = encode_value(statement.value)
    connection.execute(
        insert(orm.Current),
        {
            "statement": statement.id,
            "subject": statement.subject,
            "property": statement.property,
            "value_type": kind,
            "value": value,
        },
    )
    execute_each(
        connection,
        insert(orm.CurrentReference),
        [{"statement": statement.id, "reference": reference} for reference in sorted(statement.references)],
    )
    connection.execute(
        insert(orm.History),
        {"statement": statement.id, "body": statement, "subject": statement.subject, "from_seq": seq, "to_seq": None},
    )


def apply_statement_change(connection: Connection, change: Change) -> None:
    for removed in change.body.removed:
        remove_statement(connection, removed, change.seq)
    for added in change.body.added:
        add_statement(connection, added, change.seq)


def has_statements(connection: Connection, entity: str) -> bool:
    return connection.execute(select(exists().where(orm.Current.subject == entity))).scalar_one()


@cache
def build_statement_references_select() -> Select[str, str]:
    return (
        select(orm.CurrentReference.statement, orm.CurrentReference.reference)
        .join(orm.Current, orm.Current.statement == orm.CurrentReference.statement)
        .where(orm.Current.subject == bindparam("subject"))
    )


@cache
def build_statements_select() -> Select[str, str, str, str]:
    return (
        select(orm.Current.statement, orm.Current.property, orm.Current.value_type, orm.Current.value)
        .where(orm.Current.subject == bindparam("subject"))
        .order_by(build_number_order(orm.Current.statement))
    )


def list_statements(connection: Connection, entity: str) -> list[Statement]:
    references: dict[str, set[str]] = {}
    for statement, reference in connection.execute(build_statement_references_select(), {"subject": entity}):
        references.setdefault(statement, set()).add(reference)
    return [
        Statement(
            id=statement,
            subject=entity,
            property=prop,
            value=decode_value(kind, value),
            references=frozenset(references[statement]),
        )
        for statement, prop, kind, value in connection.execute(build_statements_select(), {"subject": entity})
    ]


def find_subjects(
    connection: Connection, prop: str, value: EntityValue | StringValue | DecimalValue | DateTimeValue
) -> list[EntityId]:
    kind, encoded_value = encode_value(value)
    return list(
        connection.scalars(
            select(orm.Current.subject)
            .distinct()
            .where(orm.Current.property == prop, orm.Current.value_type == kind, orm.Current.value == encoded_value)
            .order_by(build_number_order(orm.Current.subject))
        )
    )
