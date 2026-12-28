from datetime import datetime

from sqlalchemy import Column, ForeignKey, Integer, Table, func, text
from sqlalchemy.orm import Mapped, Unmapped, mapped_column, unmapped_column
from sqlalchemy.types import NullType

from agent_skills_mcp.atlas.tables.base import Base


class Revision(Base):
    """
    One tool call that changed a table with history.
    `time` is in UTC. `open` is 0 until the commit, which sets it to NULL.
    """

    __tablename__ = "revision"

    id: Mapped[int] = mapped_column(primary_key=True)
    time: Mapped[datetime] = mapped_column(server_default=func.current_timestamp())
    open: Mapped[int | None] = mapped_column(
        ForeignKey("revision.id", deferrable=True, initially="DEFERRED"), unique=True
    )


class HasHistory(Base):
    """A table that keeps each earlier state of its rows. `revision_id` is the revision that wrote the row."""

    __abstract__ = True

    revision_id: Unmapped[int] = unmapped_column(ForeignKey(Revision.id), server_default=text("0"))

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        match cls.__table__:
            case Table() as table:
                add_history_table(table)
            case _:
                raise TypeError(f"{cls.__name__} has no table of its own")


def add_history_table(table: Table) -> None:
    """Put the history table of a table into its metadata."""
    if untyped := [column.name for column in table.columns if isinstance(column.type, NullType)]:
        raise TypeError(f"{table.name} is defined before the table that {', '.join(untyped)} refers to")
    Table(
        f"{table.name}_history",
        table.metadata,
        *(
            Column(column.name, column.type, primary_key=column.primary_key, nullable=column.nullable)
            for column in table.columns
            if column.name != "revision_id"
        ),
        Column("revision_id", Integer, ForeignKey(Revision.id), primary_key=True),
        Column("ended_by_id", Integer, ForeignKey(Revision.id), nullable=False),
    )
