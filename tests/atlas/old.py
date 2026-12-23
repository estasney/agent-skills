import sqlite3
from contextlib import closing
from pathlib import Path

from .files import create_location


def get_old_contents() -> dict[str, bytes]:
    return {"a.sql": b"a\nsee ledger\n", "b.sql": b"see orders\n", "c.bin": b"\x00\xff"}


def restore_old_database(
    folder: Path, contents: dict[str, bytes], script_name: str = "old_database.sql"
) -> tuple[Path, Path]:
    database, location = create_location(folder, contents)
    script = Path(__file__).with_name(script_name).read_text(encoding="utf-8")
    with closing(sqlite3.connect(database)) as connection:
        connection.executescript(script.replace("/old/location", str(location)))
    return database, location


def run_statement(database: Path, statement: str) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(database)) as connection, connection:
        return connection.execute(statement).fetchall()
