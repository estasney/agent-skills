from alembic import context
from alembic.ddl.sqlite import SQLiteImpl
from sqlalchemy import Column, MetaData, PrimaryKeyConstraint, Table, Text

from agent_skills_mcp.atlas.orm import Base, SearchBase


class StrictSQLiteImpl(SQLiteImpl):
    __dialect__ = "sqlite"

    def version_table_impl(
        self, *, version_table: str, version_table_schema: str | None, version_table_pk: bool, **kw: object
    ) -> Table:
        return Table(
            version_table,
            MetaData(),
            Column("version_num", Text, nullable=False),
            *([PrimaryKeyConstraint("version_num")] if version_table_pk else []),
            schema=version_table_schema,
            sqlite_strict=True,
        )


def is_compared(name: str | None, kind: str, parents: object) -> bool:
    return kind != "table" or name is None or not name.startswith(tuple(SearchBase.metadata.tables))


context.configure(
    connection=context.config.attributes["connection"],
    target_metadata=Base.metadata,
    include_name=is_compared,
    render_as_batch=True,
)
with context.begin_transaction():
    context.run_migrations()
