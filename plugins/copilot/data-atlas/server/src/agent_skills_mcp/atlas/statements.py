from collections.abc import Collection, Sequence
from datetime import datetime
from decimal import Decimal
from functools import cache

from sqlalchemy import Connection, Select, bindparam, delete, insert, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.queries.sets import build_set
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


def remove_statements(connection: Connection, removed: dict[str, int]) -> None:
    connection.execute(
        delete(orm.CurrentReference).where(orm.CurrentReference.statement.in_(build_set("statements", str))),
        {"statements": list(removed)},
    )
    connection.execute(
        delete(orm.Current).where(orm.Current.statement.in_(build_set("statements", str))),
        {"statements": list(removed)},
    )
    execute_each(
        connection,
        update(orm.History).where(orm.History.statement == bindparam("removed")).values(to_seq=bindparam("seq")),
        [{"removed": statement, "seq": seq} for statement, seq in removed.items()],
    )


def build_current_row(statement: Statement) -> dict[str, str]:
    kind, value = encode_value(statement.value)
    return {
        "statement": statement.id,
        "subject": statement.subject,
        "property": statement.property,
        "value_type": kind,
        "value": value,
    }


def add_statements(connection: Connection, added: list[tuple[Statement, int]]) -> None:
    execute_each(connection, insert(orm.Current), [build_current_row(statement) for statement, _ in added])
    execute_each(
        connection,
        insert(orm.CurrentReference),
        [
            {"statement": statement.id, "reference": reference}
            for statement, _ in added
            for reference in sorted(statement.references)
        ],
    )
    execute_each(
        connection,
        insert(orm.History),
        [
            {
                "statement": statement.id,
                "body": statement,
                "subject": statement.subject,
                "from_seq": seq,
                "to_seq": None,
            }
            for statement, seq in added
        ],
    )


def apply_statement_changes(connection: Connection, changes: Sequence[Change]) -> None:
    add_statements(connection, [(statement, change.seq) for change in changes for statement in change.body.added])
    remove_statements(connection, {statement: change.seq for change in changes for statement in change.body.removed})


@cache
def build_statement_references_select() -> Select[str, str]:
    return (
        select(orm.CurrentReference.statement, orm.CurrentReference.reference)
        .join(orm.Current, orm.Current.statement == orm.CurrentReference.statement)
        .where(orm.Current.subject.in_(build_set("subjects", str)))
    )


@cache
def build_statements_select() -> Select[str, str, str, str, str]:
    return (
        select(
            orm.Current.statement,
            orm.Current.subject,
            orm.Current.property,
            orm.Current.value_type,
            orm.Current.value,
        )
        .where(orm.Current.subject.in_(build_set("subjects", str)))
        .order_by(build_number_order(orm.Current.statement))
    )


def list_statements(connection: Connection, entities: Collection[str]) -> dict[EntityId, list[Statement]]:
    references: dict[str, set[str]] = {}
    for statement, reference in connection.execute(build_statement_references_select(), {"subjects": list(entities)}):
        references.setdefault(statement, set()).add(reference)
    held: dict[EntityId, list[Statement]] = {entity: [] for entity in entities}
    for statement, subject, prop, kind, value in connection.execute(
        build_statements_select(), {"subjects": list(entities)}
    ):
        held[subject].append(
            Statement(
                id=statement,
                subject=subject,
                property=prop,
                value=decode_value(kind, value),
                references=frozenset(references[statement]),
            )
        )
    return held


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
