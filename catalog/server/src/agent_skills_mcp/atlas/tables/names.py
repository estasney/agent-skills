from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.names import normalize_name
from agent_skills_mcp.atlas.tables.base import Base, entity_id_column
from agent_skills_mcp.atlas.tables.history import HasHistory


def normalized_name_key() -> ForeignKey:
    return ForeignKey("normalized_name.key", deferrable=True, initially="DEFERRED")


class NormalizedName(Base):
    """
    A normalized name that search knows, with the number of its trigrams.
    The normalized form of each label and of each alias is here, and the database refuses a commit without it.
    """

    __tablename__ = "normalized_name"

    key: Mapped[str] = mapped_column(primary_key=True)
    size: Mapped[int] = mapped_column()


class Trigram(Base):
    """One trigram of a normalized name."""

    __tablename__ = "trigram"

    gram: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(ForeignKey("normalized_name.key"), primary_key=True)

    normalized_name: Mapped[NormalizedName] = relationship()


class Alias(HasHistory):
    """A name of an entity that is not its label."""

    __tablename__ = "alias"

    entity_id: Mapped[EntityId] = mapped_column(entity_id_column, ForeignKey("entity.id"), primary_key=True)
    text: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(normalized_name_key(), index=True)

    def __init__(self, text: str) -> None:
        self.text = text
        self.key = normalize_name(text)
