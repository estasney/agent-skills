from __future__ import annotations

from typing import ClassVar

from sqlalchemy import ColumnElement, ForeignKey, UniqueConstraint, func, select
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, aliased, column_property, mapped_column, relationship

from agent_skills_mcp.atlas.models.ids import EntityId, MentionId, RangeId
from agent_skills_mcp.atlas.models.ranges import Stage
from agent_skills_mcp.atlas.names import NormalizedName
from agent_skills_mcp.atlas.tables.base import Base, entity_id_column, mention_id_column, range_id_column
from agent_skills_mcp.atlas.tables.entities import Entity
from agent_skills_mcp.atlas.tables.files import Content
from agent_skills_mcp.atlas.tables.quotes import Quote


class Range(Base):
    """A part of the text of one content of a file. `start` counts code points from the start of that text."""

    __tablename__ = "range"
    __table_args__ = (UniqueConstraint("content_id", "start"),)

    id: Mapped[RangeId] = mapped_column(range_id_column, primary_key=True)
    content_id: Mapped[int] = mapped_column(ForeignKey("content.id"))
    start: Mapped[int] = mapped_column()
    stage: Mapped[Stage] = mapped_column(default=Stage.mark)

    text: ClassVar[Mapped[str]]
    """The part of the text of its content from the start of the range to the next range or the end of the text."""
    line: ClassVar[Mapped[int]]
    """The number of the line of its content where the range starts."""

    content: Mapped[Content] = relationship(lazy="joined", innerjoin=True)

    @hybrid_property
    def is_current(self) -> bool:
        """The range is part of the work: its content is the current content of a listed file."""
        return self.content.is_current

    @is_current.inplace.expression
    @classmethod
    def is_current_in_sql(cls) -> ColumnElement[bool]:
        return cls.content.has(Content.is_current)


class Mention(Base):
    """A name that a range mentions. It is unresolved until it has an entity."""

    __tablename__ = "mention"
    __table_args__ = (UniqueConstraint("range_id", "normalized_name"),)

    id: Mapped[MentionId] = mapped_column(mention_id_column, primary_key=True)
    range_id: Mapped[RangeId] = mapped_column(range_id_column, ForeignKey("range.id"))
    normalized_name: Mapped[NormalizedName] = mapped_column()
    entity_id: Mapped[EntityId | None] = mapped_column(entity_id_column, ForeignKey("entity.id"), index=True)

    range: Mapped[Range] = relationship()
    entity: Mapped[Entity | None] = relationship()
    quotes: Mapped[list[Quote]] = relationship()

    @hybrid_property
    def is_unresolved(self) -> bool:
        return self.entity_id is None

    @is_unresolved.inplace.expression
    @classmethod
    def is_unresolved_in_sql(cls) -> ColumnElement[bool]:
        return cls.entity_id.is_(None)


# The two computed columns of a range are read from its content. A read of one names it in its SELECT.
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
    select(Content.text_between(Range.start, func.coalesce(next_start, func.length(Content.text))))
    .where(Content.id == Range.content_id)
    .correlate_except(Content)
    .scalar_subquery(),
    deferred=True,
    raiseload=True,
)
Range.line = column_property(
    select(Content.line_at(Range.start))
    .where(Content.id == Range.content_id)
    .correlate_except(Content)
    .scalar_subquery(),
    deferred=True,
    raiseload=True,
)
