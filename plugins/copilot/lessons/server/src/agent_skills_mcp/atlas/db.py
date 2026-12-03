"""
The database of an atlas directory: `.work/atlas.sqlite`, with the derived index, the load offsets and the task
ledger. Several server processes can open it at the same time.
"""

from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Self
from urllib.parse import quote

from alembic import command
from alembic.config import Config
from sqlalchemy import URL, Connection, Engine, create_engine, event, text
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.pool import ConnectionPoolEntry, NullPool

from agent_skills_mcp.atlas.files import work_directory


def set_writer_pragmas(dbapi_connection: DBAPIConnection, connection_record: ConnectionPoolEntry) -> None:
    """
    A full rebuild of a large atlas can hold the write lock for minutes, so a writer waits up to five minutes.
    The wait is set first, because the change to WAL needs a lock that another connection can hold.
    Foreign keys are off in SQLite until a connection turns them on.
    """
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA busy_timeout=300000")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.close()


def begin_immediate(connection: Connection) -> None:
    """
    SQLite takes the write lock of an immediate transaction at its start, so writers that run at the same time
    wait for each other instead of failing when a read transaction tries to become a write transaction.
    """
    connection.execute(text("BEGIN IMMEDIATE"))


def writer_engine(path: Path) -> Engine:
    """
    Every transaction of this engine is an immediate transaction. Following the SQLAlchemy documentation for
    SQLite transactions, the driver's own transaction control is off and the `begin` event emits the BEGIN.
    """
    engine = create_engine(URL.create("sqlite", database=str(path)), connect_args={"isolation_level": None})
    event.listen(engine, "connect", set_writer_pragmas)
    event.listen(engine, "begin", begin_immediate)
    return engine


def set_reader_pragmas(dbapi_connection: DBAPIConnection, connection_record: ConnectionPoolEntry) -> None:
    """`mode=ro` keeps the main database read-only. `query_only` also refuses writes to attached databases."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA query_only=ON")
    cursor.close()


def reader_engine(path: Path) -> Engine:
    """
    For SQL from an agent. Each connection is new, because a statement such as `PRAGMA query_only=OFF` or
    `ATTACH` would otherwise change the connection for the next statement.
    """
    url = URL.create("sqlite", database=f"file:{quote(str(path))}", query={"mode": "ro", "uri": "true"})
    engine = create_engine(url, poolclass=NullPool)
    event.listen(engine, "connect", set_reader_pragmas)
    return engine


def upgrade(engine: Engine) -> None:
    """
    Brings the database to the newest schema inside one immediate transaction, so that processes that open a new
    atlas at the same time migrate it once.
    """
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


@dataclass(frozen=True)
class AtlasDatabase:
    """
    `writer` serves the code of the server: each of its transactions is an immediate transaction, which serializes
    writers. `reader` serves SQL from an agent: the database refuses every write on it.
    """

    writer: Engine
    reader: Engine


class AtlasDatabases:
    """
    The databases of the atlas directories that one server process serves. The first `open` of a directory
    migrates its database. Leaving the `with` block disposes every engine.
    """

    def __init__(self) -> None:
        self.lock = Lock()
        self.opened: dict[Path, AtlasDatabase] = {}

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        with self.lock:
            for database in self.opened.values():
                database.writer.dispose()
                database.reader.dispose()
            self.opened.clear()

    def open(self, atlas_dir: Path) -> AtlasDatabase:
        """Creates `.work/` with its ignore file and the database file when they are missing."""
        key = atlas_dir.resolve()
        with self.lock:
            if key not in self.opened:
                path = work_directory(key) / "atlas.sqlite"
                writer = writer_engine(path)
                upgrade(writer)
                self.opened[key] = AtlasDatabase(writer=writer, reader=reader_engine(path))
            return self.opened[key]
