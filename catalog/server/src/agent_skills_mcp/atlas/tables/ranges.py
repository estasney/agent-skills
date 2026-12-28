from __future__ import annotations

from sqlalchemy import ColumnElement, ForeignKey, Index, UniqueConstraint, and_
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, attribute_keyed_dict, mapped_column, relationship

from agent_skills_mcp.atlas.models.ids import EntityId, MentionId, RangeId
from agent_skills_mcp.atlas.models.ranges import Stage
from agent_skills_mcp.atlas.names import normalize_name
from agent_skills_mcp.atlas.tables.base import Base, entity_id_column, mention_id_column, range_id_column
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.files import File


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

    file: Mapped[File] = relationship(lazy="joined", innerjoin=True)
    mentions: Mapped[dict[str, Mention]] = relationship(
        collection_class=attribute_keyed_dict("key"), order_by="Mention.id", back_populates="range", lazy="selectin"
    )

    def add_quote(self, start: int, stop: int) -> Mention:
        """
        Record the text between two offsets of the range as a quote of the mention with that name.
        A quote that the range has at that start stays as it is.
        """
        exact = self.text[start:stop]
        mention = self.mentions.setdefault(normalize_name(exact), Mention(key=normalize_name(exact)))
        mention.quoted_at.setdefault(
            self.start + start,
            Quote(
                start=self.start + start,
                stop=self.start + stop,
                line=self.line + self.text.count("\n", 0, start),
                text=exact,
            ),
        )
        return mention

    @property
    def undecided(self) -> list[Mention]:
        return [mention for mention in self.mentions.values() if mention.entity_id is None]

    @hybrid_property
    def is_current(self) -> bool:
        """The range is part of the work: the last survey listed its file with the content that the range was cut from."""
        return self.file.listed and self.file.hash == self.hash

    @is_current.inplace.expression
    @classmethod
    def is_current_in_sql(cls) -> ColumnElement[bool]:
        return cls.file.has(and_(File.hash == cls.hash, File.listed))


class Mention(Base):
    """
    A name that a range mentions. Each place where the range has the name is a quote of the mention.
    One decision covers the mention: every quote of the name in the range is the same entity.
    """

    __tablename__ = "mention"
    __table_args__ = (UniqueConstraint("range_id", "key"),)

    id: Mapped[MentionId] = mapped_column(mention_id_column, primary_key=True)
    range_id: Mapped[RangeId] = mapped_column(range_id_column, ForeignKey("range.id"))
    key: Mapped[str] = mapped_column()
    entity_id: Mapped[EntityId | None] = mapped_column(entity_id_column, ForeignKey("entity.id"), index=True)

    range: Mapped[Range] = relationship(back_populates="mentions")
    entity: Mapped[Entity | None] = relationship()
    quoted_at: Mapped[dict[int, Quote]] = relationship(collection_class=attribute_keyed_dict("start"), lazy="selectin")

    @property
    def quotes(self) -> list[str]:
        """The exact text of each quote, as a set: each text one time. The order means nothing."""
        return sorted({quote.text for quote in self.quoted_at.values()})


class Quote(Base):
    """
    One place where the text has the name of a mention, with the exact text there.
    `start` and `stop` count code points from the file start.
    """

    __tablename__ = "quote"

    mention_id: Mapped[MentionId] = mapped_column(mention_id_column, ForeignKey("mention.id"), primary_key=True)
    start: Mapped[int] = mapped_column(primary_key=True)
    stop: Mapped[int] = mapped_column()
    line: Mapped[int] = mapped_column()
    text: Mapped[str] = mapped_column()
