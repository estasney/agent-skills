from dataclasses import dataclass

from sqlalchemy import (
    CTE,
    REAL,
    ColumnElement,
    Integer,
    Select,
    SQLColumnExpression,
    bindparam,
    cast,
    column,
    exists,
    func,
    literal,
    or_,
    select,
    true,
    union_all,
)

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


def select_step(
    sought: CTE, step: int, score: SQLColumnExpression[float], name: SQLColumnExpression[int]
) -> Select[str, int, float, int]:
    return select(sought.c.name.label("sought"), literal(step).label("step"), score.label("score"), name.label("name"))


def select_exact(sought: CTE) -> Select[str, int, float, int]:
    return select_step(sought, 0, literal(0.0), orm.Name.id).join_from(sought, orm.Name, orm.Name.key == sought.c.key)


def select_same_words(sought: CTE) -> Select[str, int, float, int]:
    return select_step(sought, 1, literal(0.0), orm.Name.id).join_from(
        sought, orm.Name, orm.Name.words == sought.c.words
    )


def list_findable() -> list[ColumnElement[bool]]:
    return [
        orm.Entity.merged_into.is_(None),
        or_(
            exists().where(orm.File.entity == orm.Entity.id),
            exists().where(orm.Item.entity == orm.Entity.id),
        ),
    ]


def select_best_matches(
    sought: CTE, step: int, table: type[orm.NameWords | orm.NameGrams], wanted: ColumnElement[str]
) -> Select[str, int, float, int]:
    best = (
        select(orm.Name.id, table.rank)
        .join_from(table, orm.Name, orm.Name.id == table.rowid)
        .join(orm.Entity, orm.Entity.id == orm.Name.entity)
        .where(column(table.__tablename__).op("MATCH")(wanted), *list_findable())
        .order_by(table.rank)
        .limit(bindparam("limit"))
        .correlate(sought)
        .subquery()
    )
    packed = select(func.json_group_array(func.json_array(best.c.id, best.c.rank))).correlate(sought).scalar_subquery()
    each = func.json_each(packed).table_valued("value")
    return (
        select_step(
            sought, step, cast(each.c.value.op("->>")("$[1]"), REAL), cast(each.c.value.op("->>")("$[0]"), Integer)
        )
        .join_from(sought, each, true())
        .where(wanted.is_not(None))
    )


def select_stemmed(sought: CTE) -> Select[str, int, float, int]:
    return select_best_matches(sought, 2, orm.NameWords, sought.c.stems)


def select_containing(sought: CTE) -> Select[str, int, float, int]:
    return select_best_matches(sought, 3, orm.NameGrams, sought.c.parts)


def select_similar(sought: CTE, earlier: CTE) -> Select[str, int, float, int]:
    filled = (
        select(earlier.c.sought)
        .join(orm.Name, orm.Name.id == earlier.c.name)
        .join(orm.Entity, orm.Entity.id == orm.Name.entity)
        .where(*list_findable())
        .group_by(earlier.c.sought)
        .having(func.count(orm.Entity.id.distinct()) >= bindparam("limit"))
        .cte("filled")
        .prefix_with("MATERIALIZED")
    )
    grams = func.json_each(sought.c.grams).table_valued("value")
    threshold = bindparam("threshold", type_=REAL)
    shared = (
        select(sought.c.name.label("sought"), sought.c.size, orm.Trigram.name, func.count().label("count"))
        .select_from(sought)
        .join(grams, true())
        .join(orm.Trigram, orm.Trigram.gram == grams.c.value)
        .where(sought.c.name.not_in(select(filled.c.sought)))
        .group_by(sought.c.name, orm.Trigram.name)
        .having(cast(func.count(), REAL) / sought.c.size >= threshold)
        .cte("shared")
        .prefix_with("MATERIALIZED")
    )
    similarity = cast(shared.c.count, REAL) / (shared.c.size + orm.Name.size - shared.c.count)
    return (
        select(shared.c.sought, literal(4).label("step"), (-similarity).label("score"), orm.Name.id.label("name"))
        .join_from(shared, orm.Name, orm.Name.id == shared.c.name)
        .where(similarity >= threshold)
    )


def select_first_names(sought: CTE, *steps: Select[str, int, float, int]) -> Select[str, int, str, str, str]:
    earlier = union_all(*steps).cte("earlier").prefix_with("MATERIALIZED")
    found = union_all(select(earlier), select_similar(sought, earlier)).cte("found")
    order = (found.c.step, found.c.score, orm.Name.entity, orm.Name.id)
    ranked = (
        select(
            found.c.sought,
            found.c.step,
            orm.Entity.id.label("entity"),
            orm.Entity.label,
            orm.Entity.description,
            orm.Name.name,
            func.min(found.c.step).over(partition_by=found.c.sought).label("best"),
            func.row_number().over(partition_by=found.c.sought, order_by=order).label("position"),
            func.row_number().over(partition_by=(found.c.sought, orm.Name.entity), order_by=order).label("repeat"),
        )
        .join_from(found, orm.Name, orm.Name.id == found.c.name)
        .join(orm.Entity, orm.Entity.id == orm.Name.entity)
        .where(*list_findable())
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
        sought, select_exact(sought), select_same_words(sought), select_stemmed(sought), select_containing(sought)
    )


def select_candidates() -> Select[str, int, str, str, str]:
    sought = select_sought()
    return select_first_names(sought, select_same_words(sought), select_stemmed(sought), select_containing(sought))
