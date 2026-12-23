import sqlite3


def fetch_rows(
    connection: sqlite3.Connection, query: str, *args: str | float | None
) -> list[tuple[str | int | None, ...]]:
    return [tuple(row) for row in connection.execute(query, args).fetchall()]


def require_text(value: str | int | None) -> str:
    match value:
        case str():
            return value
        case _:
            raise TypeError(value)


def require_number(value: str | int | None) -> int:
    match value:
        case int():
            return value
        case _:
            raise TypeError(value)
