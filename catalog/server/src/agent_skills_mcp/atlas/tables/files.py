import os
from pathlib import Path

from sqlalchemy import ColumnElement, ForeignKey, UniqueConstraint, and_
from sqlalchemy.ext.hybrid import hybrid_method, hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from agent_skills_mcp.atlas.tables.base import Base


class File(Base):
    """
    A file in the inventory, as the last survey of its location found it. An entity can have it as a linked file.
    `hash` is the hash of what the file held at that survey.
    The content of the file with that hash is its current content.
    """

    __tablename__ = "file"

    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(unique=True)
    hash: Mapped[str] = mapped_column()
    listed: Mapped[bool] = mapped_column()

    @hybrid_method
    def is_inside(self, folder: Path) -> bool:
        return folder in Path(self.path).parents

    @is_inside.inplace.expression
    @classmethod
    def is_inside_in_sql(cls, folder: Path) -> ColumnElement[bool]:
        return cls.path.startswith(f"{folder}{os.sep}", autoescape=True)


class Content(Base):
    """
    One content of a file: the whole text that a survey found in the file, stored one time.
    A file that changes gets a new content. The earlier content stays, with its ranges.
    No two contents of one file have the same hash. A file that is not text has no content.
    `text` is read only when code asks for it, so a read of a content or of a range does not read the whole text.
    """

    __tablename__ = "content"
    __table_args__ = (UniqueConstraint("file_id", "hash"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    file_id: Mapped[int] = mapped_column(ForeignKey("file.id"))
    hash: Mapped[str] = mapped_column()
    text: Mapped[str] = mapped_column(deferred=True)

    file: Mapped[File] = relationship(lazy="joined", innerjoin=True)

    @hybrid_property
    def is_current(self) -> bool:
        """The last survey listed the file, and the file held this content."""
        return self.file.listed and self.file.hash == self.hash

    @is_current.inplace.expression
    @classmethod
    def is_current_in_sql(cls) -> ColumnElement[bool]:
        return cls.file.has(and_(File.hash == cls.hash, File.listed))
