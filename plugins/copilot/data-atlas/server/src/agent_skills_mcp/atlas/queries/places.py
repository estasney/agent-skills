from sqlalchemy import FromClause, and_

from agent_skills_mcp.atlas import orm


def join_places() -> FromClause:
    return orm.Item.__table__.join(
        orm.Mention.__table__, and_(orm.Mention.item == orm.Item.id, orm.Mention.lease == orm.Item.lease)
    )
