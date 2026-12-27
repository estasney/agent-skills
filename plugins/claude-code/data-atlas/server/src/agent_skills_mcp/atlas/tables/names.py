import re
import unicodedata

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from agent_skills_mcp.atlas.models.ids import EntityId
from agent_skills_mcp.atlas.tables.base import Base, entity_id_column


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


def spelling_key() -> ForeignKey:
    return ForeignKey("spelling.key", deferrable=True, initially="DEFERRED")


class Alias(Base):
    """A name of an entity that is not its label."""

    __tablename__ = "alias"

    entity_id: Mapped[EntityId] = mapped_column(entity_id_column, ForeignKey("entity.id"), primary_key=True)
    text: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(spelling_key(), index=True)

    def __init__(self, text: str) -> None:
        self.text = text
        self.key = fold_name(text)


class Spelling(Base):
    """
    A folded name that search knows, with the number of its trigrams.
    The folded form of each label and of each alias is here, and the database refuses a commit without it.
    """

    __tablename__ = "spelling"

    key: Mapped[str] = mapped_column(primary_key=True)
    size: Mapped[int] = mapped_column()


class Trigram(Base):
    """One trigram of a spelling."""

    __tablename__ = "trigram"

    gram: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(ForeignKey("spelling.key"), primary_key=True)

    spelling: Mapped[Spelling] = relationship()
