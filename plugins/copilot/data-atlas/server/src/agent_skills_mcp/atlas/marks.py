from collections.abc import Collection
from typing import Annotated

from pydantic import StringConstraints
from sqlalchemy import Connection, ScalarSelect, Text, and_, bindparam, insert, literal, select, update
from sqlalchemy.orm import InstrumentedAttribute, aliased

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.chunks import Chunk, Held, Stage
from agent_skills_mcp.atlas.db import execute_each
from agent_skills_mcp.atlas.names import normalize
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.records import Closed, EntityId

ItemRef = Annotated[str, StringConstraints(pattern=r"^M[1-9][0-9]*$")]


class Marked(Closed):
    id: ItemRef
    number: int
    name: str
    annotations: list[int]
    quotes: list[str]


class Unlined(Closed):
    annotation: int
    file: EntityId
    version: str
    start: int


class MentionRow(Closed):
    item: ItemRef
    file: EntityId
    quote: str
    line: int | None


class AnnotatedMention(Closed):
    annotation: int
    entity: EntityId
    file: EntityId
    start: int
    end: int
    exact: str


class NoItem(LookupError):
    def __init__(self, item: str) -> None:
        super().__init__(item)
        self.item = item


class NotCommitted(ValueError):
    def __init__(self, item: str) -> None:
        super().__init__(item)
        self.item = item


class NotFinished(ValueError):
    def __init__(self, item: str) -> None:
        super().__init__(item)
        self.item = item


def format_item_id(number: int) -> ItemRef:
    return f"M{number}"


def list_unlined(connection: Connection, entities: Collection[EntityId]) -> list[Unlined]:
    return [
        Unlined(annotation=annotation, file=file, version=version, start=start)
        for annotation, file, version, start in connection.execute(
            select(orm.Annotation.id, orm.Annotation.file, orm.Annotation.version, orm.Annotation.start)
            .join(orm.EntityMention, orm.EntityMention.annotation == orm.Annotation.id)
            .where(orm.EntityMention.entity.in_(build_set("entities", str)), orm.Annotation.line.is_(None))
            .order_by(orm.Annotation.id),
            {"entities": list(entities)},
        )
    ]


def save_lines(connection: Connection, lines: dict[int, int]) -> None:
    execute_each(
        connection,
        update(orm.Annotation).where(orm.Annotation.id == bindparam("annotation")).values(line=bindparam("found")),
        [{"annotation": annotation, "found": line} for annotation, line in lines.items()],
    )


def read_chunk_items(connection: Connection, chunk: Chunk) -> list[Marked]:
    found: dict[int, Marked] = {}
    for number, name, annotation, quote in connection.execute(
        select(orm.Item.id, orm.Item.name, orm.Annotation.id, orm.Annotation.exact)
        .select_from(orm.StageCommit)
        .join(orm.Item, orm.Item.range == orm.StageCommit.lease)
        .join(orm.Mention, orm.Mention.item == orm.Item.id)
        .join(orm.Annotation, orm.Annotation.id == orm.Mention.annotation)
        .where(orm.StageCommit.chunk == chunk.id, orm.StageCommit.stage == Stage.MARK.value)
        .order_by(orm.Item.id, orm.Annotation.start, orm.Annotation.stop)
    ):
        before = found.get(number) or Marked(
            id=format_item_id(number), number=number, name=name, annotations=[], quotes=[]
        )
        found[number] = before.model_copy(
            update={
                "annotations": [*before.annotations, annotation],
                "quotes": sorted({*before.quotes, quote}),
            }
        )
    return list(found.values())


def store_annotation(connection: Connection, held: Held, start: int, end: int, quote: str) -> int:
    chunk = held.passage.chunk
    line = held.passage.line + held.passage.text.count("\n", 0, start - chunk.start)
    connection.execute(
        insert(orm.Annotation).prefix_with("OR IGNORE"),
        {"file": chunk.file, "version": chunk.version, "start": start, "stop": end, "line": line, "exact": quote},
    )
    return connection.execute(
        select(orm.Annotation.id).where(
            orm.Annotation.file == chunk.file,
            orm.Annotation.version == chunk.version,
            orm.Annotation.start == start,
            orm.Annotation.stop == end,
        )
    ).scalar_one()


def store_item(connection: Connection, lease: int, name: str) -> int:
    connection.execute(insert(orm.Item).prefix_with("OR IGNORE"), {"range": lease, "name": name})
    return connection.execute(select(orm.Item.id).where(orm.Item.range == lease, orm.Item.name == name)).scalar_one()


def store_mark(connection: Connection, held: Held, start: int, end: int) -> int:
    chunk = held.passage.chunk
    quote = held.passage.text[start - chunk.start : end - chunk.start]
    annotation = store_annotation(connection, held, start, end, quote)
    item = store_item(connection, held.lease, normalize(quote))
    connection.execute(insert(orm.Mention).prefix_with("OR IGNORE"), {"item": item, "annotation": annotation})
    return item


def read_item(connection: Connection, number: int) -> Marked:
    rows = connection.execute(
        select(orm.Item.name, orm.Annotation.id, orm.Annotation.exact)
        .join(orm.Mention, orm.Mention.item == orm.Item.id)
        .join(orm.Annotation, orm.Annotation.id == orm.Mention.annotation)
        .where(orm.Item.id == number)
        .order_by(orm.Annotation.start, orm.Annotation.stop)
    ).all()
    return Marked(
        id=format_item_id(number),
        number=number,
        name=rows[0][0],
        annotations=[annotation for _, annotation, _ in rows],
        quotes=sorted({quote for _, _, quote in rows}),
    )


def read_finished_item(connection: Connection, item: ItemRef) -> Marked:
    marked, resolved = aliased(orm.StageCommit), aliased(orm.StageCommit)
    match connection.execute(
        select(orm.Item.id, marked.chunk.is_not(None), resolved.chunk.is_not(None))
        .join(orm.Lease, orm.Lease.id == orm.Item.range)
        .outerjoin(
            marked,
            and_(marked.chunk == orm.Lease.chunk, marked.stage == Stage.MARK.value, marked.lease == orm.Lease.id),
        )
        .outerjoin(resolved, and_(resolved.chunk == orm.Lease.chunk, resolved.stage == Stage.RESOLVE.value))
        .where(orm.Item.id == literal(item.removeprefix("M"), Text))
    ).one_or_none():
        case None:
            raise NoItem(item)
        case (_, False, _):
            raise NotCommitted(item)
        case (_, _, False):
            raise NotFinished(item)
        case (number, _, _):
            return read_item(connection, number)


def build_marked_item(annotation: InstrumentedAttribute[int]) -> ScalarSelect[int]:
    return (
        select(orm.Item.id)
        .select_from(orm.Mention)
        .join(orm.Item, orm.Item.id == orm.Mention.item)
        .join(orm.Lease, orm.Lease.id == orm.Item.range)
        .join(
            orm.StageCommit,
            and_(
                orm.StageCommit.chunk == orm.Lease.chunk,
                orm.StageCommit.stage == Stage.MARK.value,
                orm.StageCommit.lease == orm.Lease.id,
            ),
        )
        .where(orm.Mention.annotation == annotation)
        .scalar_subquery()
    )


def list_mentions(connection: Connection, entity: EntityId) -> list[MentionRow]:
    return [
        MentionRow(item=format_item_id(item), file=file, quote=quote, line=line)
        for item, file, quote, line in connection.execute(
            select(build_marked_item(orm.Annotation.id), orm.Annotation.file, orm.Annotation.exact, orm.Annotation.line)
            .select_from(orm.EntityMention)
            .join(orm.Annotation, orm.Annotation.id == orm.EntityMention.annotation)
            .where(orm.EntityMention.entity == entity)
            .order_by(
                build_number_order(orm.Annotation.file),
                orm.Annotation.start,
                orm.Annotation.stop,
                orm.Annotation.id,
            )
        )
    ]


def list_annotated(connection: Connection) -> list[AnnotatedMention]:
    return [
        AnnotatedMention(annotation=annotation, entity=entity, file=file, start=start, end=stop, exact=exact)
        for annotation, entity, file, start, stop, exact in connection.execute(
            select(
                orm.EntityMention.annotation,
                orm.EntityMention.entity,
                orm.Annotation.file,
                orm.Annotation.start,
                orm.Annotation.stop,
                orm.Annotation.exact,
            )
            .join(orm.Annotation, orm.Annotation.id == orm.EntityMention.annotation)
            .order_by(orm.EntityMention.annotation)
        )
    ]
