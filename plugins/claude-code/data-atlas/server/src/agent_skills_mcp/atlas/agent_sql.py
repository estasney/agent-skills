"""
The values of SQL from an agent: the values it binds, the rows it reads, and the tables and columns it may read.
`index.query_read_only` runs the statement, and `index.index_tables` describes the tables.
"""

from dataclasses import dataclass

# A plain alias and not a `type` statement: Pydantic writes a `type` alias into a tool's input schema as a `$defs`
# entry, and the plain alias as the union in place.
SqlParameter = str | int | float | bool | None
type SqlValue = int | float | str | bytes | None


@dataclass(frozen=True)
class QueryResult:
    columns: tuple[str, ...]
    rows: tuple[tuple[SqlValue, ...], ...]
    truncated: bool


@dataclass(frozen=True)
class ColumnDescription:
    name: str
    comment: str | None


@dataclass(frozen=True)
class TableDescription:
    name: str
    comment: str | None
    columns: tuple[ColumnDescription, ...]
