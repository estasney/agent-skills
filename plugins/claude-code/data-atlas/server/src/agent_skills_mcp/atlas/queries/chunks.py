from sqlalchemy import ColumnElement, FromClause, and_, bindparam, exists

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.models.inventory import State


def join_current_files() -> FromClause:
    return orm.Chunk.__table__.join(
        orm.File.__table__, and_(orm.File.version == orm.Chunk.version, orm.File.state == State.LISTED)
    )


def build_held_condition() -> ColumnElement[bool]:
    return exists().where(orm.Lease.chunk == orm.Chunk.id, orm.Lease.held_until > bindparam("now"))
