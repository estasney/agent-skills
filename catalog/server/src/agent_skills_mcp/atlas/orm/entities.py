from sqlalchemy import DDL, ForeignKey, Index, UniqueConstraint, event
from sqlalchemy.orm import Mapped, mapped_column

from agent_skills_mcp.atlas.orm.base import Base, SearchBase


class Entity(Base):
    __tablename__ = "entity"
    __table_args__ = (
        Index("entity_terms", "label_key", "description_key"),
        Index("entity_merged_into", "merged_into"),
        {"sqlite_strict": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column()
    description: Mapped[str] = mapped_column()
    label_key: Mapped[str] = mapped_column()
    description_key: Mapped[str] = mapped_column()
    merged_into: Mapped[int | None] = mapped_column(ForeignKey("entity.id"))


class Name(Base):
    __tablename__ = "name"
    __table_args__ = (
        UniqueConstraint("entity", "name"),
        Index("name_key", "key"),
        Index("name_same_words", "words"),
        {"sqlite_strict": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    entity: Mapped[int] = mapped_column(ForeignKey("entity.id"))
    name: Mapped[str] = mapped_column()
    key: Mapped[str] = mapped_column()
    words: Mapped[str] = mapped_column()
    size: Mapped[int] = mapped_column()


class Trigram(Base):
    __tablename__ = "trigram"
    __table_args__ = ({"sqlite_strict": True, "sqlite_with_rowid": False},)

    gram: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[int] = mapped_column(primary_key=True)


class NameWords(SearchBase):
    __tablename__ = "name_words"

    rowid: Mapped[int] = mapped_column(primary_key=True)
    words: Mapped[str] = mapped_column()
    rank: Mapped[float] = mapped_column()


class NameGrams(SearchBase):
    __tablename__ = "name_grams"

    rowid: Mapped[int] = mapped_column(primary_key=True)
    words: Mapped[str] = mapped_column()
    rank: Mapped[float] = mapped_column()


for statement in (
    "CREATE VIRTUAL TABLE name_words USING fts5 "
    "(words, content = 'name', content_rowid = 'id', tokenize = 'porter unicode61 remove_diacritics 2')",
    "CREATE VIRTUAL TABLE name_grams USING fts5 (words, content = 'name', content_rowid = 'id', tokenize = 'trigram')",
    "CREATE TRIGGER name_indexed AFTER INSERT ON name BEGIN "
    "INSERT INTO name_words (rowid, words) VALUES (new.id, new.words); "
    "INSERT INTO name_grams (rowid, words) VALUES (new.id, new.words); END",
):
    event.listen(Name.__table__, "after_create", DDL(statement))
