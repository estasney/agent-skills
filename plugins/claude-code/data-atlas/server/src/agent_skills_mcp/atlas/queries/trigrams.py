import json

from sqlalchemy import REAL, Select, cast, func, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.queries.ordering import build_number_order


def build_similar_select(pieces: set[str], threshold: float) -> Select[str, str]:
    wanted = func.json_each(json.dumps(sorted(pieces))).table_valued("value")
    count = func.count()
    near = (
        select(orm.Trigram.name, count.label("shared"))
        .where(orm.Trigram.gram.in_(select(wanted.c.value)))
        .group_by(orm.Trigram.name)
        .having(cast(count, REAL) / len(pieces) >= threshold)
        .cte("near")
        .prefix_with("MATERIALIZED")
    )
    similarity = cast(near.c.shared, REAL) / (len(pieces) + orm.TrigramName.size - near.c.shared)
    scored = (
        select(orm.TrigramName.entity, orm.TrigramName.key, similarity.label("similarity"))
        .join(near, orm.TrigramName.id == near.c.name)
        .cte("scored")
    )
    return (
        select(scored.c.entity, scored.c.key)
        .where(scored.c.similarity >= threshold)
        .order_by(scored.c.similarity.desc(), build_number_order(scored.c.entity), scored.c.key)
    )
