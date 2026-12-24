from collections.abc import Mapping, Sequence

from sqlalchemy import Connection, Delete, Insert, Row, Update
from sqlalchemy.sql.dml import ReturningInsert


def execute_each(
    connection: Connection, statement: Insert | Update | Delete, rows: Sequence[Mapping[str, object]]
) -> None:
    if rows:
        connection.execute(statement, rows)


def return_each[*Found](
    connection: Connection, statement: ReturningInsert[*Found], rows: Sequence[Mapping[str, object]]
) -> Sequence[Row[*Found]]:
    return connection.execute(statement, rows).all() if rows else []
