from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from agent_skills_mcp.atlas.models.ids import MentionId
from agent_skills_mcp.atlas.tables.base import Base, mention_id_column


class Quote(Base):
    """`start` and `stop` count code points from the start of the content."""

    __tablename__ = "quote"

    mention_id: Mapped[MentionId] = mapped_column(mention_id_column, ForeignKey("mention.id"), primary_key=True)
    start: Mapped[int] = mapped_column(primary_key=True)
    stop: Mapped[int] = mapped_column()
