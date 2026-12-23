from typing import ClassVar

from sqlalchemy import (
    REAL,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    column,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from agent_skills_mcp.atlas import records
from agent_skills_mcp.atlas.columns import JSONSQLAdapter
from agent_skills_mcp.atlas.ddl import build_log_triggers, build_search_tables


class Base(DeclarativeBase):
    __table_args__: ClassVar = {"sqlite_strict": True}
    type_annotation_map: ClassVar = {
        str: Text,
        float: REAL,
        list[str]: JSONSQLAdapter(list[str]),
        records.Agent: JSONSQLAdapter(records.Agent),
        records.Body: JSONSQLAdapter(records.Body),
        records.Statement: JSONSQLAdapter(records.Statement),
    }


class SearchBase(DeclarativeBase):
    type_annotation_map: ClassVar = {str: Text, float: REAL}


class Setting(Base):
    __tablename__ = "setting"

    name: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[str] = mapped_column()


class Counter(Base):
    __tablename__ = "counter"

    prefix: Mapped[str] = mapped_column(primary_key=True)
    last: Mapped[int] = mapped_column()


class Entity(Base):
    __tablename__ = "entity"

    id: Mapped[str] = mapped_column(primary_key=True)


class Reference(Base):
    __tablename__ = "reference"
    __table_args__ = (UniqueConstraint("agent", "material"), {"sqlite_strict": True})

    id: Mapped[str] = mapped_column(primary_key=True)
    agent: Mapped[records.Agent] = mapped_column()
    material: Mapped[str] = mapped_column()


class Change(Base):
    __tablename__ = "change"
    __table_args__ = (UniqueConstraint("entity", "seq"), {"sqlite_strict": True, "sqlite_autoincrement": True})

    number: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[str] = mapped_column(ForeignKey("entity.id"))
    seq: Mapped[int] = mapped_column()
    agent: Mapped[records.Agent] = mapped_column()
    at: Mapped[str] = mapped_column()
    body: Mapped[records.Body] = mapped_column()


class Current(Base):
    __tablename__ = "current"
    __table_args__ = (
        Index("current_subject", "subject", "property"),
        Index("current_value", "property", "value_type", "value"),
        {"sqlite_strict": True},
    )

    statement: Mapped[str] = mapped_column(primary_key=True)
    subject: Mapped[str] = mapped_column(ForeignKey("entity.id"))
    property: Mapped[str] = mapped_column(ForeignKey("entity.id"))
    value_type: Mapped[str] = mapped_column()
    value: Mapped[str] = mapped_column()


class CurrentReference(Base):
    __tablename__ = "current_reference"

    statement: Mapped[str] = mapped_column(ForeignKey("current.statement"), primary_key=True)
    reference: Mapped[str] = mapped_column(ForeignKey("reference.id"), primary_key=True)


class History(Base):
    __tablename__ = "history"
    __table_args__ = (Index("history_subject", "subject", "from_seq"), {"sqlite_strict": True})

    statement: Mapped[str] = mapped_column(primary_key=True)
    body: Mapped[records.Statement] = mapped_column()
    subject: Mapped[str] = mapped_column(ForeignKey("entity.id"))
    from_seq: Mapped[int] = mapped_column()
    to_seq: Mapped[int | None] = mapped_column()


class Label(Base):
    __tablename__ = "label"

    entity: Mapped[str] = mapped_column(ForeignKey("entity.id"), primary_key=True)
    label: Mapped[str] = mapped_column()


class LabelHistory(Base):
    __tablename__ = "label_history"

    entity: Mapped[str] = mapped_column(ForeignKey("entity.id"), primary_key=True)
    label: Mapped[str | None] = mapped_column()
    from_seq: Mapped[int] = mapped_column(primary_key=True)
    to_seq: Mapped[int | None] = mapped_column()


class Description(Base):
    __tablename__ = "description"
    __table_args__ = (Index("description_key", "key"), {"sqlite_strict": True})

    entity: Mapped[str] = mapped_column(ForeignKey("entity.id"), primary_key=True)
    description: Mapped[str] = mapped_column()
    key: Mapped[str] = mapped_column()


class DescriptionHistory(Base):
    __tablename__ = "description_history"

    entity: Mapped[str] = mapped_column(ForeignKey("entity.id"), primary_key=True)
    description: Mapped[str | None] = mapped_column()
    from_seq: Mapped[int] = mapped_column(primary_key=True)
    to_seq: Mapped[int | None] = mapped_column()


class Alias(Base):
    __tablename__ = "alias"

    entity: Mapped[str] = mapped_column(ForeignKey("entity.id"), primary_key=True)
    alias: Mapped[str] = mapped_column(primary_key=True)


class Redirect(Base):
    __tablename__ = "redirect"

    entity: Mapped[str] = mapped_column(ForeignKey("entity.id"), primary_key=True)
    target: Mapped[str] = mapped_column(ForeignKey("entity.id"))


class EntityMention(Base):
    __tablename__ = "entity_mention"
    __table_args__ = (Index("entity_mention_entity", "entity"), {"sqlite_strict": True})

    annotation: Mapped[int] = mapped_column(ForeignKey("annotation.id"), primary_key=True)
    entity: Mapped[str] = mapped_column(ForeignKey("entity.id"))


class Term(Base):
    __tablename__ = "term"
    __table_args__ = (PrimaryKeyConstraint("key", "entity"), {"sqlite_strict": True})

    entity: Mapped[str] = mapped_column(ForeignKey("entity.id"))
    key: Mapped[str] = mapped_column()


class TermName(Base):
    __tablename__ = "term_name"
    __table_args__ = (PrimaryKeyConstraint("key", "entity", "name"), {"sqlite_strict": True})

    entity: Mapped[str] = mapped_column(ForeignKey("entity.id"))
    name: Mapped[str] = mapped_column()
    key: Mapped[str] = mapped_column()


class TrigramName(Base):
    __tablename__ = "trigram_name"
    __table_args__ = (UniqueConstraint("entity", "key"), {"sqlite_strict": True})

    id: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[str] = mapped_column(ForeignKey("entity.id"))
    key: Mapped[str] = mapped_column()
    size: Mapped[int] = mapped_column()


class Trigram(Base):
    __tablename__ = "trigram"
    __table_args__ = ({"sqlite_strict": True, "sqlite_with_rowid": False},)

    gram: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[int] = mapped_column(primary_key=True)


class TermWords(SearchBase):
    __tablename__ = "term_words"

    rowid: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[str] = mapped_column()
    key: Mapped[str] = mapped_column()
    rank: Mapped[float] = mapped_column()


class TermGrams(SearchBase):
    __tablename__ = "term_grams"

    rowid: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[str] = mapped_column()
    key: Mapped[str] = mapped_column()
    rank: Mapped[float] = mapped_column()


class ListedText(Base):
    __tablename__ = "listed_text"
    __table_args__ = (CheckConstraint(column("text").in_((0, 1))), {"sqlite_strict": True})

    file: Mapped[str] = mapped_column(ForeignKey("entity.id"), primary_key=True)
    version: Mapped[str] = mapped_column(primary_key=True)
    text: Mapped[int] = mapped_column()


class LatestListing(Base):
    __tablename__ = "latest_listing"

    location: Mapped[str] = mapped_column(primary_key=True)
    entries: Mapped[list[str]] = mapped_column()


class Unopened(Base):
    __tablename__ = "unopened"

    location: Mapped[str] = mapped_column(ForeignKey("latest_listing.location"), primary_key=True)
    path: Mapped[str] = mapped_column(primary_key=True)


class Chunk(Base):
    __tablename__ = "chunk"
    __table_args__ = (
        ForeignKeyConstraint(["file", "version"], ["listed_text.file", "listed_text.version"]),
        UniqueConstraint("file", "version", "start"),
        {"sqlite_strict": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    file: Mapped[str] = mapped_column()
    version: Mapped[str] = mapped_column()
    start: Mapped[int] = mapped_column()
    stop: Mapped[int] = mapped_column()


class Lease(Base):
    __tablename__ = "lease"
    __table_args__ = (
        Index("lease_chunk", "chunk", "held_until"),
        {"sqlite_strict": True, "sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    chunk: Mapped[int] = mapped_column(ForeignKey("chunk.id"))
    held_until: Mapped[float] = mapped_column()


class StageCommit(Base):
    __tablename__ = "stage_commit"
    __table_args__ = (CheckConstraint(column("stage").in_(("mark", "resolve"))), {"sqlite_strict": True})

    chunk: Mapped[int] = mapped_column(ForeignKey("chunk.id"), primary_key=True)
    stage: Mapped[str] = mapped_column(primary_key=True)
    lease: Mapped[int] = mapped_column(ForeignKey("lease.id"))


class Annotation(Base):
    __tablename__ = "annotation"
    __table_args__ = (
        ForeignKeyConstraint(["file", "version"], ["listed_text.file", "listed_text.version"]),
        UniqueConstraint("file", "version", "start", "stop"),
        {"sqlite_strict": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    file: Mapped[str] = mapped_column()
    version: Mapped[str] = mapped_column()
    start: Mapped[int] = mapped_column()
    stop: Mapped[int] = mapped_column()
    line: Mapped[int] = mapped_column()
    exact: Mapped[str] = mapped_column()


class Item(Base):
    __tablename__ = "item"
    __table_args__ = (UniqueConstraint("range", "name"), {"sqlite_strict": True, "sqlite_autoincrement": True})

    id: Mapped[int] = mapped_column(primary_key=True)
    range: Mapped[int] = mapped_column(ForeignKey("lease.id"))
    name: Mapped[str] = mapped_column()


class Mention(Base):
    __tablename__ = "mention"
    __table_args__ = (Index("mention_annotation", "annotation"), {"sqlite_strict": True})

    item: Mapped[int] = mapped_column(ForeignKey("item.id"), primary_key=True)
    annotation: Mapped[int] = mapped_column(ForeignKey("annotation.id"), primary_key=True)


class Decision(Base):
    __tablename__ = "decision"

    lease: Mapped[int] = mapped_column(ForeignKey("lease.id"), primary_key=True)
    item: Mapped[int] = mapped_column(ForeignKey("item.id"), primary_key=True)
    entity: Mapped[str] = mapped_column(ForeignKey("entity.id"))


for each in (*build_search_tables(), *build_log_triggers()):
    event.listen(Base.metadata, "after_create", each)
