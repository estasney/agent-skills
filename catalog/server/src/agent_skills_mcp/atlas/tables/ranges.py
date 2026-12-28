from __future__ import annotations

from typing import ClassVar

from sqlalchemy import ColumnElement, ForeignKey, UniqueConstraint, func, select
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, aliased, attribute_keyed_dict, column_property, mapped_column, relationship

from agent_skills_mcp.atlas.models.ids import EntityId, MentionId, RangeId
from agent_skills_mcp.atlas.models.ranges import Stage
from agent_skills_mcp.atlas.names import normalize_name
from agent_skills_mcp.atlas.tables.base import Base, entity_id_column, mention_id_column, range_id_column
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.files import Content
from agent_skills_mcp.atlas.tables.quotes import Quote


class Range(Base):
    """
    A part of the text of one content of a file. An agent marks its names and resolves them.
    `start` counts code points from the start of the text. `line` is the line of the text where the range starts.
    A range ends where the next range of its content starts. The last range ends at the end of the text.
    So the ranges of a content do not overlap, and they leave no gap between them.
    No two ranges of a content have the same start.
    The database does not check that one range of a content starts at 0.
    `cut_text_into_ranges` is the one function that makes ranges, and its first range starts at 0.
    """

    __tablename__ = "range"
    __table_args__ = (UniqueConstraint("content_id", "start"),)

    id: Mapped[RangeId] = mapped_column(range_id_column, primary_key=True)
    content_id: Mapped[int] = mapped_column(ForeignKey("content.id"))
    start: Mapped[int] = mapped_column()
    line: Mapped[int] = mapped_column()
    stage: Mapped[Stage] = mapped_column(default=Stage.mark)

    text: ClassVar[Mapped[str]]
    """
    The part of the text of its content from the start of the range to the start of the next range of that content,
    or to the end of the text. The database cuts the part, and only when code asks for it.
    The expression is at the end of this module, because it reads the table of the ranges a second time.
    """

    content: Mapped[Content] = relationship(lazy="joined", innerjoin=True)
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
        """The range is part of the work: its content is the current content of a listed file."""
        return self.content.is_current

    @is_current.inplace.expression
    @classmethod
    def is_current_in_sql(cls) -> ColumnElement[bool]:
        return cls.content.has(Content.is_current)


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


following = aliased(Range)
next_start = (
    select(following.start)
    .where(following.content_id == Range.content_id, following.start > Range.start)
    .order_by(following.start)
    .limit(1)
    .correlate_except(following)
    .scalar_subquery()
)
Range.text = column_property(
    select(
        func.substr(Content.text, Range.start + 1, func.coalesce(next_start, func.length(Content.text)) - Range.start)
    )
    .where(Content.id == Range.content_id)
    .correlate_except(Content)
    .scalar_subquery(),
    deferred=True,
)
