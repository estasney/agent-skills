from sqlalchemy import Select, exists, or_, select

from agent_skills_mcp.atlas import orm


def select_findable_names() -> Select[int, str]:
    return (
        select(orm.Name.entity, orm.Name.words)
        .join(orm.Entity, orm.Entity.id == orm.Name.entity)
        .where(
            orm.Entity.merged_into.is_(None),
            or_(
                exists().where(orm.File.entity == orm.Entity.id),
                exists().where(orm.Item.entity == orm.Entity.id),
            ),
        )
    )
