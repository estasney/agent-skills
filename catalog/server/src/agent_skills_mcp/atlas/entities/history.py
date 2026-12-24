from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Connection, insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.database.engine import execute_each
from agent_skills_mcp.atlas.models.changes import Agent, Body


def append_changes(connection: Connection, agent: Agent, now: datetime, changes: Sequence[tuple[int, Body]]) -> None:
    execute_each(
        connection,
        insert(orm.Change),
        [{"entity": entity, "agent": agent, "at": now, "body": body} for entity, body in changes],
    )
