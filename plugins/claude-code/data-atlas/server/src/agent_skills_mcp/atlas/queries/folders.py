from sqlalchemy import CTE, ColumnElement, Nullable, ScalarSelect, Select, Text, and_, literal, select
from sqlalchemy.orm import aliased

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.queries.joins import CrossJoin, prevent_index_use
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.vocabulary import Start


def build_folder_walk(entity: str) -> CTE:
    below = select(literal(entity, Text).label("id")).cte("below", recursive=True)
    parent = below.alias("parent")
    part = orm.Current
    inside = and_(part.property == Start.PART_OF.value, part.value_type == "entity", part.value == parent.c.id)
    return below.union(select(part.subject).select_from(CrossJoin(parent, part.__table__, inside)))


def build_first_text(subject: ColumnElement[str], prop: Start) -> ScalarSelect[str]:
    found = aliased(orm.Current)
    return (
        select(found.value)
        .where(found.subject == subject, found.property == prop.value, prevent_index_use(found.value_type) == "string")
        .order_by(build_number_order(found.statement))
        .limit(1)
        .scalar_subquery()
    )


def build_files_select(source: str) -> Select[str, str | None, str, str | None]:
    below = build_folder_walk(source)
    kind = orm.Current
    is_file = and_(
        kind.subject == below.c.id,
        kind.property == Start.INSTANCE_OF.value,
        prevent_index_use(kind.value_type) == "entity",
        prevent_index_use(kind.value) == Start.FILE.value,
    )
    return (
        select(
            below.c.id,
            Nullable(orm.Label.label),
            build_first_text(below.c.id, Start.PATH),
            Nullable(build_first_text(below.c.id, Start.INVENTORY_REASON)),
        )
        .select_from(CrossJoin(below, kind.__table__, is_file))
        .outerjoin(orm.Label, orm.Label.entity == below.c.id)
    )
