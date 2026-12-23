from collections import Counter
from collections.abc import Sequence
from datetime import datetime
from functools import cache

from sqlalchemy import Connection, Select, func, insert, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each, read_next_number
from agent_skills_mcp.atlas.indexing import apply_index_changes
from agent_skills_mcp.atlas.mentions import apply_mention_changes
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.records import Agent, Body, Change, EntityId
from agent_skills_mcp.atlas.statements import apply_statement_changes
from agent_skills_mcp.atlas.terms import apply_term_changes


@cache
def build_last_select() -> Select[str, int]:
    return (
        select(orm.Change.entity, func.max(orm.Change.seq))
        .where(orm.Change.entity.in_(build_set("entities", str)))
        .group_by(orm.Change.entity)
    )


def apply_changes(connection: Connection, changes: Sequence[Change]) -> None:
    apply_statement_changes(connection, changes)
    apply_term_changes(connection, changes)
    apply_mention_changes(connection, changes)
    apply_index_changes(connection, changes)


def record_changes(
    connection: Connection, agent: Agent, now: datetime, bodies: Sequence[tuple[EntityId, Body]]
) -> None:
    last = Counter(
        dict(connection.execute(build_last_select(), {"entities": list({entity for entity, _ in bodies})}).all())
    )
    changes: list[Change] = []
    for number, (entity, body) in enumerate(bodies, read_next_number(connection, orm.Change.number)):
        last[entity] += 1
        changes.append(Change(number=number, entity=entity, seq=last[entity], agent=agent, at=now, body=body))
    execute_each(
        connection,
        insert(orm.Change),
        [
            {
                "number": each.number,
                "entity": each.entity,
                "seq": each.seq,
                "agent": agent,
                "at": now.isoformat(),
                "body": each.body,
            }
            for each in changes
        ],
    )
    apply_changes(connection, changes)


def list_changes(connection: Connection) -> list[Change]:
    return [
        Change(number=number, entity=entity, seq=seq, agent=agent, at=datetime.fromisoformat(at), body=body)
        for number, entity, seq, agent, at, body in connection.execute(
            select(
                orm.Change.number,
                orm.Change.entity,
                orm.Change.seq,
                orm.Change.agent,
                orm.Change.at,
                orm.Change.body,
            ).order_by(orm.Change.number)
        )
    ]
