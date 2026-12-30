from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.names import NormalizedName
from agent_skills_mcp.atlas.tables.base import Base, entity_id_column
from agent_skills_mcp.atlas.tables.history import HasHistory


class TrigramCount(Base):
    """The number of trigrams of a normalized name that search knows."""

    __tablename__ = "trigram_count"

    key: Mapped[NormalizedName] = mapped_column(primary_key=True)
    count: Mapped[int] = mapped_column()


class Trigram(Base):
    """One trigram of a normalized name."""

    __tablename__ = "trigram"

    gram: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[NormalizedName] = mapped_column(ForeignKey("trigram_count.key"), primary_key=True)

    trigram_count: Mapped[TrigramCount] = relationship()


class Alias(HasHistory):
    """A name of an entity that is not its label."""

    __tablename__ = "alias"

    entity_id: Mapped[EntityId] = mapped_column(entity_id_column, ForeignKey("entity.id"), primary_key=True)
    text: Mapped[str] = mapped_column(primary_key=True)
    normalized_text: Mapped[NormalizedName] = mapped_column(
        ForeignKey("trigram_count.key", deferrable=True, initially="DEFERRED"), index=True
    )
