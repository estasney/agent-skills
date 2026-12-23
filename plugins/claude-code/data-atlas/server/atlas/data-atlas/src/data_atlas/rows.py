import sqlite3


def rows(connection: sqlite3.Connection, query: str, *args: str | float | None) -> list[tuple[str | int | None, ...]]:
    return [tuple(row) for row in connection.execute(query, args).fetchall()]


def text(value: str | int | None) -> str:
    match value:
        case str():
            return value
        case _:
            raise TypeError(value)


def number(value: str | int | None) -> int:
    match value:
        case int():
            return value
        case _:
            raise TypeError(value)
