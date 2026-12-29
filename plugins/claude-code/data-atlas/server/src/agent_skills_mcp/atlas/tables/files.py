from sqlalchemy import ColumnElement, ForeignKey, SQLColumnExpression, UniqueConstraint, and_, func
from sqlalchemy.ext.hybrid import hybrid_method, hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from agent_skills_mcp.atlas.models.inventory import FolderPrefix
from agent_skills_mcp.atlas.tables.base import Base


class File(Base):
    """A file in the inventory, as the last ingest of its root folder found it."""

    __tablename__ = "file"

    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(unique=True)
    hash: Mapped[str] = mapped_column()
    listed: Mapped[bool] = mapped_column()

    @hybrid_method
    def is_inside(self, prefix: FolderPrefix) -> bool:
        return self.path.startswith(prefix)

    @is_inside.inplace.expression
    @classmethod
    def is_inside_in_sql(cls, prefix: FolderPrefix) -> ColumnElement[bool]:
        return cls.path.startswith(prefix, autoescape=True)


class Content(Base):
    """One content of a file: the whole text that an ingest found in the file, stored one time."""

    __tablename__ = "content"
    __table_args__ = (UniqueConstraint("file_id", "hash"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("file.id"))
    hash: Mapped[str] = mapped_column()
    text: Mapped[str] = mapped_column(deferred=True)

    file: Mapped[File] = relationship(lazy="joined", innerjoin=True)

    @hybrid_property
    def is_current(self) -> bool:
        """The last ingest listed the file, and the file held this content."""
        return self.file.listed and self.file.hash == self.hash

    @is_current.inplace.expression
    @classmethod
    def is_current_in_sql(cls) -> ColumnElement[bool]:
        return cls.file.has(and_(File.hash == cls.hash, File.listed))

    @classmethod
    def text_between(cls, start: SQLColumnExpression[int], stop: SQLColumnExpression[int]) -> ColumnElement[str]:
        """In SQL: the part of the text from one offset to the next. An offset counts code points."""
        return func.substr(cls.text, start + 1, stop - start)

    @classmethod
    def line_at(cls, offset: SQLColumnExpression[int]) -> ColumnElement[int]:
        """In SQL: the number of the line that the text has at an offset. The first line is 1."""
        before = func.substr(cls.text, 1, offset)
        return 1 + func.length(before) - func.length(func.replace(before, "\n", ""))
