from datetime import datetime

from sqlalchemy import Connection, func, insert, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.indexing import apply_index_change
from agent_skills_mcp.atlas.mentions import apply_mention_change
from agent_skills_mcp.atlas.records import Agent, Body, Change, EntityId
from agent_skills_mcp.atlas.statements import apply_statement_change
from agent_skills_mcp.atlas.terms import apply_term_change


def apply_change(connection: Connection, change: Change) -> None:
    apply_statement_change(connection, change)
    apply_term_change(connection, change)
    apply_mention_change(connection, change)
    apply_index_change(connection, change)


def record_change(connection: Connection, agent: Agent, now: datetime, entity: EntityId, body: Body) -> None:
    seq = (
        connection.execute(select(func.count()).select_from(orm.Change).where(orm.Change.entity == entity)).scalar_one()
        + 1
    )
    number = connection.execute(
        insert(orm.Change).returning(orm.Change.number),
        {"entity": entity, "seq": seq, "agent": agent, "at": now.isoformat(), "body": body},
    ).scalar_one()
    apply_change(connection, Change(number=number, entity=entity, seq=seq, agent=agent, at=now, body=body))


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
