"""Types of agent SQL: bound values, rows and readable tables."""

from dataclasses import dataclass

# A plain alias, so Pydantic inlines the union in a tool schema instead of a `$defs` entry.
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
