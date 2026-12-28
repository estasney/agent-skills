import os
from pathlib import Path

from sqlalchemy import ColumnElement
from sqlalchemy.ext.hybrid import hybrid_method
from sqlalchemy.orm import Mapped, mapped_column

from agent_skills_mcp.atlas.tables.base import Base


class File(Base):
    """A file in the inventory, as the last survey of its location found it. An entity can have it as a linked file."""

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
