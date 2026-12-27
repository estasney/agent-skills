from __future__ import annotations

from sqlalchemy import ColumnElement, ForeignKey, Index, UniqueConstraint, and_
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, attribute_keyed_dict, mapped_column, relationship

from agent_skills_mcp.atlas.models.ids import EntityId, ItemId, RangeId
from agent_skills_mcp.atlas.models.ranges import Stage
from agent_skills_mcp.atlas.names import normalize_name
from agent_skills_mcp.atlas.tables.base import entity_id_column, item_id_column, range_id_column
from agent_skills_mcp.atlas.tables.entities import Entity, File
from agent_skills_mcp.atlas.tables.history import HasHistory


class Range(HasHistory):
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

    file: Mapped[File] = relationship(lazy="joined", innerjoin=True)
    items: Mapped[dict[str, Item]] = relationship(
        collection_class=attribute_keyed_dict("key"), order_by="Item.id", back_populates="range", lazy="selectin"
    )

    def add_mention(self, start: int, stop: int) -> Item:
        """
        Record the text between two offsets of the range as a mention of the item with that name.
        A mention that the range has at that start stays as it is.
        """
        quote = self.text[start:stop]
        item = self.items.setdefault(normalize_name(quote), Item(key=normalize_name(quote)))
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


class Item(HasHistory):
    """One name in a range. Every mention of the name in the range is the same entity."""

    __tablename__ = "item"
    __table_args__ = (UniqueConstraint("range_id", "key"),)

    id: Mapped[ItemId] = mapped_column(item_id_column, primary_key=True)
    range_id: Mapped[RangeId] = mapped_column(range_id_column, ForeignKey("range.id"))
    key: Mapped[str] = mapped_column()
    entity_id: Mapped[EntityId | None] = mapped_column(entity_id_column, ForeignKey("entity.id"), index=True)

    range: Mapped[Range] = relationship(back_populates="items")
    entity: Mapped[Entity | None] = relationship()
    mentions: Mapped[dict[int, Mention]] = relationship(collection_class=attribute_keyed_dict("start"), lazy="selectin")

    @property
    def quotes(self) -> list[str]:
        """The exact text of each mention, as a set: each text one time. The order means nothing."""
        return sorted({mention.quote for mention in self.mentions.values()})


class Mention(HasHistory):
    """One place where the text has the name of an item. `start` and `stop` count code points from the file start."""

    __tablename__ = "mention"

    item_id: Mapped[ItemId] = mapped_column(item_id_column, ForeignKey("item.id"), primary_key=True)
    start: Mapped[int] = mapped_column(primary_key=True)
    stop: Mapped[int] = mapped_column()
    line: Mapped[int] = mapped_column()
    quote: Mapped[str] = mapped_column()
