from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path
from typing import Annotated, override

from pydantic import TypeAdapter
from sqlalchemy import ColumnElement, Dialect, ForeignKey, Index, Integer, TypeDecorator, UniqueConstraint, and_
from sqlalchemy.ext.hybrid import hybrid_method, hybrid_property
from sqlalchemy.orm import DeclarativeBase, Mapped, attribute_keyed_dict, mapped_column, relationship

from agent_skills_mcp.atlas.models import (
    EntityId,
    ItemId,
    RangeId,
    Stage,
    StartsWithLetter,
    starts_with_m,
    starts_with_q,
    starts_with_r,
)


def fold_name(text: str) -> str:
    """The form in which two names are equal. Case and extra white space do not count."""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def split_trigrams(key: str) -> set[str]:
    """The pieces of three characters in each word of a folded name, cut as PostgreSQL's pg_trgm cuts them."""
    return {
        padded[at : at + 3]
        for word in re.findall(r"[^\W_]+", key)
        for padded in [f"  {word} "]
        for at in range(len(padded) - 2)
    }


class LetteredIdColumn(TypeDecorator[str]):
    """
    An integer column. Its value outside the database has the letter before the number, such as Q12.
    Each value is checked on its way in and on its way out.
    """

    impl = Integer
    cache_ok = True

    def __init__(self, starts_with: StartsWithLetter) -> None:
        super().__init__()
        self.starts_with = starts_with
        self.adapter = TypeAdapter[str](Annotated[str, starts_with])

    @override
    def process_bind_param(self, value: object, dialect: Dialect) -> int | None:
        match value:
            case None:
                return None
            case _:
                return int(self.adapter.validate_python(value).removeprefix(self.starts_with.letter))

    @override
    def process_result_value(self, value: object, dialect: Dialect) -> str | None:
        match value:
            case None:
                return None
            case _:
                return self.adapter.validate_python(f"{self.starts_with.letter}{value}")


entity_id_column = LetteredIdColumn(starts_with_q)
item_id_column = LetteredIdColumn(starts_with_m)
range_id_column = LetteredIdColumn(starts_with_r)


class Base(DeclarativeBase):
    pass


class Entity(Base):
    """A thing that the files name."""

    __tablename__ = "entity"
    __table_args__ = (UniqueConstraint("label", "description"),)

    id: Mapped[EntityId] = mapped_column(entity_id_column, primary_key=True)
    label: Mapped[str] = mapped_column()
    description: Mapped[str] = mapped_column()
    merged_into_id: Mapped[EntityId | None] = mapped_column(entity_id_column, ForeignKey("entity.id"))

    merged_into: Mapped[Entity | None] = relationship(
        remote_side="Entity.id", back_populates="merged_from", lazy="joined", join_depth=1
    )
    merged_from: Mapped[list[Entity]] = relationship(back_populates="merged_into")
    names: Mapped[dict[str, Name]] = relationship(
        collection_class=attribute_keyed_dict("text"), back_populates="entity", lazy="selectin"
    )
    items: Mapped[list[Item]] = relationship(back_populates="entity")
    files: Mapped[list[File]] = relationship(back_populates="entity", lazy="selectin")

    def __init__(self, label: str, description: str) -> None:
        self.label = label
        self.description = description
        self.add_name(label)

    @hybrid_property
    def is_merged(self) -> bool:
        return self.merged_into_id is not None

    @is_merged.inplace.expression
    @classmethod
    def is_merged_in_sql(cls) -> ColumnElement[bool]:
        return cls.merged_into_id.is_not(None)

    @property
    def merge_target(self) -> Entity:
        """The entity that this id leads to after merges."""
        return self.merged_into or self

    @property
    def aliases(self) -> list[str]:
        return sorted(self.names.keys() - {self.label})

    def add_name(self, text: str) -> None:
        """Search finds the entity by this name from now on. A name that the entity has stays as it is."""
        self.names.setdefault(text, Name(text))


class Name(Base):
    """A label or an alias of an entity, with what search needs to find it."""

    __tablename__ = "name"
    __table_args__ = (UniqueConstraint("entity_id", "text"), Index("name_key", "key"))

    id: Mapped[int] = mapped_column(primary_key=True)
    entity_id: Mapped[EntityId] = mapped_column(entity_id_column, ForeignKey("entity.id"))
    text: Mapped[str] = mapped_column()
    key: Mapped[str] = mapped_column()
    size: Mapped[int] = mapped_column()

    entity: Mapped[Entity] = relationship(back_populates="names")
    trigrams: Mapped[list[Trigram]] = relationship()

    def __init__(self, text: str) -> None:
        self.text = text
        self.key = fold_name(text)
        self.trigrams = [Trigram(gram=gram) for gram in split_trigrams(self.key)]
        self.size = len(self.trigrams)


class Trigram(Base):
    __tablename__ = "trigram"

    gram: Mapped[str] = mapped_column(primary_key=True)
    name_id: Mapped[int] = mapped_column(ForeignKey("name.id"), primary_key=True)


class File(Base):
    """A file in the inventory, as the last survey of its location found it."""

    __tablename__ = "file"

    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(unique=True)
    hash: Mapped[str] = mapped_column()
    listed: Mapped[bool] = mapped_column()
    entity_id: Mapped[EntityId | None] = mapped_column(entity_id_column, ForeignKey("entity.id"), index=True)

    entity: Mapped[Entity | None] = relationship(back_populates="files")
    ranges: Mapped[list[Range]] = relationship(back_populates="file")

    @hybrid_method
    def is_inside(self, folder: Path) -> bool:
        return folder in Path(self.path).parents

    @is_inside.inplace.expression
    @classmethod
    def is_inside_in_sql(cls, folder: Path) -> ColumnElement[bool]:
        return cls.path.startswith(f"{folder}{os.sep}", autoescape=True)


class Range(Base):
    """A part of the text of one content of a file. An agent marks its names and resolves them."""

    __tablename__ = "range"
    __table_args__ = (Index("range_file", "file_id", "hash"),)

    id: Mapped[RangeId] = mapped_column(range_id_column, primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("file.id"))
    hash: Mapped[str] = mapped_column()
    start: Mapped[int] = mapped_column()
    line: Mapped[int] = mapped_column()
    text: Mapped[str] = mapped_column()
    stage: Mapped[Stage] = mapped_column(default=Stage.mark)

    file: Mapped[File] = relationship(back_populates="ranges", lazy="joined", innerjoin=True)
    items: Mapped[dict[str, Item]] = relationship(
        collection_class=attribute_keyed_dict("key"), order_by="Item.id", back_populates="range", lazy="selectin"
    )

    def add_mention(self, start: int, stop: int) -> Item:
        """
        Record the text between two offsets of the range as a mention of the item with that name.
        A mention that the range has at that start stays as it is.
        """
        quote = self.text[start:stop]
        item = self.items.setdefault(fold_name(quote), Item(key=fold_name(quote)))
        item.mentions.setdefault(
            self.start + start,
            Mention(
                start=self.start + start,
                stop=self.start + stop,
                line=self.line + self.text.count("\n", 0, start),
                quote=quote,
            ),
        )
        return item

    @property
    def undecided(self) -> list[Item]:
        return [item for item in self.items.values() if item.entity_id is None]

    @hybrid_property
    def is_current(self) -> bool:
        """The range is part of the work: the last survey listed its file with the content that the range was cut from."""
        return self.file.listed and self.file.hash == self.hash

    @is_current.inplace.expression
    @classmethod
    def is_current_in_sql(cls) -> ColumnElement[bool]:
        return cls.file.has(and_(File.hash == cls.hash, File.listed))


class Item(Base):
    """One name in a range. Every mention of the name in the range is the same entity."""

    __tablename__ = "item"
    __table_args__ = (UniqueConstraint("range_id", "key"),)

    id: Mapped[ItemId] = mapped_column(item_id_column, primary_key=True)
    range_id: Mapped[RangeId] = mapped_column(range_id_column, ForeignKey("range.id"))
    key: Mapped[str] = mapped_column()
    entity_id: Mapped[EntityId | None] = mapped_column(entity_id_column, ForeignKey("entity.id"), index=True)

    range: Mapped[Range] = relationship(back_populates="items")
    entity: Mapped[Entity | None] = relationship(back_populates="items")
    mentions: Mapped[dict[int, Mention]] = relationship(collection_class=attribute_keyed_dict("start"), lazy="selectin")

    @property
    def quotes(self) -> list[str]:
        return sorted({mention.quote for mention in self.mentions.values()})


class Mention(Base):
    """One place where the text has the name of an item. `start` and `stop` count code points from the file start."""

    __tablename__ = "mention"
    __table_args__ = (UniqueConstraint("item_id", "start"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    item_id: Mapped[ItemId] = mapped_column(item_id_column, ForeignKey("item.id"))
    start: Mapped[int] = mapped_column()
    stop: Mapped[int] = mapped_column()
    line: Mapped[int] = mapped_column()
    quote: Mapped[str] = mapped_column()
