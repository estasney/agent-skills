from collections.abc import Collection

from sqlalchemy import REAL, Select, cast, func, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.queries.entities import select_findable_names
from agent_skills_mcp.atlas.queries.sets import build_set


def build_similar_select(grams: Collection[str], threshold: float) -> Select[int, str]:
    shared = (
        select(orm.Trigram.name, func.count().label("count"))
        .where(orm.Trigram.gram.in_(build_set("grams", list[str]).params(grams=sorted(grams))))
        .group_by(orm.Trigram.name)
        .having(cast(func.count(), REAL) / len(grams) >= threshold)
        .cte("shared")
        .prefix_with("MATERIALIZED")
    )
    similarity = cast(shared.c.count, REAL) / (len(grams) + orm.Name.size - shared.c.count)
    return (
        select_findable_names()
        .join(shared, shared.c.name == orm.Name.id)
        .where(similarity >= threshold)
        .order_by(similarity.desc(), orm.Name.entity, orm.Name.words)
    )
