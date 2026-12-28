from datetime import datetime

from sqlalchemy import Column, ForeignKey, Integer, Table, func, text
from sqlalchemy.orm import Mapped, Unmapped, mapped_column, unmapped_column
from sqlalchemy.types import NullType

from agent_skills_mcp.atlas.tables.base import Base


class Revision(Base):
    """
    One tool call that changed a table with history, as one commit in Git. A call that changes no such table has none.
    A trigger adds the revision at the first change of such a table in a transaction.
    Each change of such a table in the transaction gets its id.
    `time` is the time of that first change, in UTC.
    `open` is 0 from then until the commit, which sets it to NULL. It is unique, so at most one revision is open.
    No revision has the id 0, and the foreign key waits for the commit.
    So the database refuses a commit that leaves a revision open.
    """

    __tablename__ = "revision"

    id: Mapped[int] = mapped_column(primary_key=True)
    time: Mapped[datetime] = mapped_column(server_default=func.current_timestamp())
    open: Mapped[int | None] = mapped_column(
        ForeignKey("revision.id", deferrable=True, initially="DEFERRED"), unique=True
    )


class HasHistory(Base):
    """
    A table that keeps each earlier state of its rows, as a system-versioned table of SQL:2011.
    Only a table of knowledge about an entity has history, as Wikidata keeps the revisions of an entity.
    These are the entities, the aliases and the links of files. A table that records how the text was read has none.
    The table holds the current rows. `revision_id` is the revision that wrote the row.
    A second table has the same name with `_history` at the end. It holds each earlier row.
    Three triggers on the table do the work in the database, so no other code writes a revision or a history row.
    The migrations have the triggers as SQL text. A trigger names each column of its table.
    So a migration that changes the columns of the table replaces its triggers.
    The class has no attribute for `revision_id`, because a trigger writes the column after the ORM wrote the row.
    A new row has 0, the id of no revision. The insert trigger gives it the open revision in the same statement.
    The foreign key refuses a row that keeps 0.
    """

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
    """
    Put the history table of a table into its metadata. Its columns come from the table, so no class lists them twice.
    It has the columns of the table without their constraints, and `ended_by_id`, the revision that ended the row.
    Its primary key is the one of the table with `revision_id`, because a row has one state from one revision.
    A foreign key column without a type gets its type when the table that it refers to exists.
    So that table comes first, and a column that has no type yet stops the import.
    """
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
