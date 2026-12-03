from collections.abc import Callable, Iterable, Mapping
from contextlib import ExitStack
from pathlib import Path
from typing import Self

from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import Claim, Passage, Reading, Rejected, Upheld
from agent_skills_mcp.atlas.db import Atlas, AtlasDatabase
from agent_skills_mcp.atlas.index import add_records
from agent_skills_mcp.atlas.projects import Project, add_project


def the_project() -> Project:
    return Project(id="shop-0000", origin="example.com/acme/shop")


class Atlases:
    """One atlas per directory, each with the test project."""

    def __init__(self) -> None:
        self.stack = ExitStack()
        self.opened: dict[Path, Atlas] = {}

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.stack.close()
        self.opened.clear()

    def open(self, directory: Path) -> AtlasDatabase:
        key = directory.resolve()
        if key not in self.opened:
            self.opened[key] = self.stack.enter_context(Atlas(key / "atlas.sqlite"))
        database = self.opened[key].open()
        with database.writer.begin() as connection:
            add_project(connection, the_project())
        return database


def add_cited_revisions(connection: Connection, claims: Iterable[Claim], readings: Iterable[Reading]) -> None:
    cited = [
        (claim.evidence.document, claim.evidence.revision) for claim in claims if isinstance(claim.evidence, Passage)
    ]
    rows = [{"document": document, "revision": revision, "text": ""} for document, revision in cited] + [
        {"document": reading.document, "revision": reading.revision, "text": ""} for reading in readings
    ]
    if rows:
        connection.execute(insert(orm.Document).on_conflict_do_nothing(), rows)


def fill(directory: Path, claims: Iterable[Claim] = (), verdicts: Iterable[Upheld | Rejected] = ()) -> Path:
    """Add records to the atlas of the directory."""
    claims = list(claims)
    with Atlases() as atlases, atlases.open(directory).writer.begin() as connection:
        add_cited_revisions(connection, claims, [])
        add_records(connection, the_project().id, claims, verdicts)
    return directory


def records_by(directory: Path, table: type[orm.Claim] | type[orm.Verdict], producer: str) -> list[str]:
    """Records of one producer, as JSON, oldest first."""
    with Atlases() as atlases, atlases.open(directory).reader.connect() as connection:
        rows = connection.scalars(
            select(table.record).where(table.producer_name == producer).order_by(table.recorded, table.id)
        )
        return list(rows)


def located(call_tool: Callable[[str, Mapping[str, object]], str], working_dir: Path) -> str:
    return call_tool("atlas_locate", {"working_dir": str(working_dir)})
