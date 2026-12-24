from dataclasses import dataclass

from sqlalchemy import CTE, REAL, Select, bindparam, cast, column, exists, func, literal, or_, select, true, union_all

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.orm.base import JSONSQLAdapter


@dataclass(frozen=True)
class Sought:
    name: str
    key: str
    words: str
    stems: str | None
    parts: str | None
    grams: list[str]


def select_sought() -> CTE:
    each = func.json_each(bindparam("sought", type_=JSONSQLAdapter(list[Sought]))).table_valued("value")
    return select(
        each.c.value.op("->>")("$.name").label("name"),
        each.c.value.op("->>")("$.key").label("key"),
        each.c.value.op("->>")("$.words").label("words"),
        each.c.value.op("->>")("$.stems").label("stems"),
        each.c.value.op("->>")("$.parts").label("parts"),
        each.c.value.op("->")("$.grams").label("grams"),
        func.json_array_length(each.c.value, "$.grams").label("size"),
    ).cte("sought")


def select_exact(sought: CTE) -> Select[str, int, float, int]:
    return select(sought.c.name, literal(0), literal(0.0), orm.Name.id).join_from(
        sought, orm.Name, orm.Name.key == sought.c.key
    )


def select_same_words(sought: CTE) -> Select[str, int, float, int]:
    return select(sought.c.name, literal(1), literal(0.0), orm.Name.id).join_from(
        sought, orm.Name, orm.Name.words == sought.c.words
    )


def select_stemmed(sought: CTE) -> Select[str, int, float, int]:
    return (
        select(sought.c.name, literal(2), orm.NameWords.rank, orm.NameWords.rowid)
        .join_from(sought, orm.NameWords, column(orm.NameWords.__tablename__).op("MATCH")(sought.c.stems))
        .where(sought.c.stems.is_not(None))
    )


def select_containing(sought: CTE) -> Select[str, int, float, int]:
    return (
        select(sought.c.name, literal(3), orm.NameGrams.rank, orm.NameGrams.rowid)
        .join_from(sought, orm.NameGrams, column(orm.NameGrams.__tablename__).op("MATCH")(sought.c.parts))
        .where(sought.c.parts.is_not(None))
    )


def select_similar(sought: CTE) -> Select[str, int, float, int]:
    grams = func.json_each(sought.c.grams).table_valued("value")
    threshold = bindparam("threshold", type_=REAL)
    shared = (
        select(sought.c.name.label("sought"), sought.c.size, orm.Trigram.name, func.count().label("count"))
        .select_from(sought)
        .join(grams, true())
        .join(orm.Trigram, orm.Trigram.gram == grams.c.value)
        .group_by(sought.c.name, orm.Trigram.name)
        .having(cast(func.count(), REAL) / sought.c.size >= threshold)
        .cte("shared")
        .prefix_with("MATERIALIZED")
    )
    similarity = cast(shared.c.count, REAL) / (shared.c.size + orm.Name.size - shared.c.count)
    return (
        select(shared.c.sought, literal(4), -similarity, orm.Name.id)
        .join_from(shared, orm.Name, orm.Name.id == shared.c.name)
        .where(similarity >= threshold)
    )


def select_first_names(*steps: Select[str, int, float, int]) -> Select[str, int, str, str, str]:
    found = union_all(*steps).cte("found")
    sought, step, score, name = found.c
    order = (step, score, orm.Name.entity, orm.Name.id)
    ranked = (
        select(
            sought.label("sought"),
            step.label("step"),
            orm.Entity.id.label("entity"),
            orm.Entity.label,
            orm.Entity.description,
            orm.Name.name,
            func.min(step).over(partition_by=sought).label("best"),
            func.row_number().over(partition_by=sought, order_by=order).label("position"),
            func.row_number().over(partition_by=(sought, orm.Name.entity), order_by=order).label("repeat"),
        )
        .join_from(found, orm.Name, orm.Name.id == name)
        .join(orm.Entity, orm.Entity.id == orm.Name.entity)
        .where(
            orm.Entity.merged_into.is_(None),
            or_(
                exists().where(orm.File.entity == orm.Entity.id),
                exists().where(orm.Item.entity == orm.Entity.id),
            ),
        )
        .cte("ranked")
    )
    first = (
        select(
            ranked,
            func.row_number().over(partition_by=ranked.c.sought, order_by=ranked.c.position).label("place"),
        )
        .where(ranked.c.repeat == 1)
        .cte("first")
    )
    return (
        select(first.c.sought, first.c.entity, first.c.label, first.c.description, first.c.name)
        .where(or_(first.c.step == 0, (first.c.best > 0) & (first.c.place <= bindparam("limit"))))
        .order_by(first.c.sought, first.c.place)
    )


def select_hits() -> Select[str, int, str, str, str]:
    sought = select_sought()
    return select_first_names(
        select_exact(sought),
        select_same_words(sought),
        select_stemmed(sought),
        select_containing(sought),
        select_similar(sought),
    )


def select_candidates() -> Select[str, int, str, str, str]:
    sought = select_sought()
    return select_first_names(
        select_same_words(sought), select_stemmed(sought), select_containing(sought), select_similar(sought)
    )
