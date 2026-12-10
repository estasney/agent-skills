from collections.abc import Callable, Iterable, Mapping
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple, Self

from sqlalchemy import Connection, Engine, select
from sqlalchemy.dialects.sqlite import insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import Claim, Passage, Reading, Rejected, Upheld
from agent_skills_mcp.atlas.db import open_engines
from agent_skills_mcp.atlas.index import add_records
from agent_skills_mcp.atlas.projects import Project, add_project
from agent_skills_mcp.atlas.units import numbered_lines


def build_test_project() -> Project:
    return Project(id="shop-0000", origin="example.com/acme/shop")


class Engines(NamedTuple):
    writer: Engine
    reader: Engine


class Atlases:
    """One atlas per directory."""

    def __init__(self) -> None:
        self.stack = ExitStack()
        self.opened: dict[Path, Engines] = {}

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.stack.close()
        self.opened.clear()

    def open(self, directory: Path) -> Engines:
        """The atlas of the directory, as it is: opening writes nothing."""
        key = directory.resolve()
        if key not in self.opened:
            self.opened[key] = Engines(*self.stack.enter_context(open_engines(key / "atlas.sqlite")))
        return self.opened[key]

    def open_with_project(self, directory: Path) -> Engines:
        """The atlas of the directory, with the test project and its default glossary added if they are missing."""
        database = self.open(directory)
        with database.writer.begin() as connection:
            add_project(connection, build_test_project(), datetime(2026, 12, 1, tzinfo=UTC))
        return database


def add_cited_revisions(connection: Connection, claims: Iterable[Claim], readings: Iterable[Reading]) -> None:
    cited = [
        (claim.evidence.document, claim.evidence.revision) for claim in claims if isinstance(claim.evidence, Passage)
    ]
    rows = [
        {"document": document, "revision": revision, "text": "", "about": document, "reader": "agent", "kind": "code"}
        for document, revision in cited
    ] + [
        {
            "document": reading.document,
            "revision": reading.revision,
            "text": "",
            "about": reading.document,
            "reader": "agent",
            "kind": "code",
        }
        for reading in readings
    ]
    if rows:
        connection.execute(insert(orm.Document).on_conflict_do_nothing(), rows)


def fill(directory: Path, claims: Iterable[Claim] = (), verdicts: Iterable[Upheld | Rejected] = ()) -> Path:
    claims = list(claims)
    with Atlases() as atlases, atlases.open_with_project(directory).writer.begin() as connection:
        add_cited_revisions(connection, claims, [])
        add_records(connection, build_test_project().id, claims, verdicts)
    return directory


def records_by(directory: Path, table: type[orm.Claim] | type[orm.Verdict], producer: str) -> list[str]:
    """Records of one producer, as JSON, oldest first."""
    with Atlases() as atlases, atlases.open(directory).reader.connect() as connection:
        rows = connection.scalars(
            select(table.record).where(table.producer_name == producer).order_by(table.recorded, table.id)
        )
        return list(rows)


def locate_project(call_tool: Callable[[str, Mapping[str, object]], str], working_dir: Path) -> str:
    return call_tool("atlas_locate", {"working_dir": str(working_dir)})


def whole_documents(listed: str) -> list[dict[str, object]]:
    """A slice of each listed document, line 1 to its last."""
    return [
        {"document": document, "first_line": 1, "last_line": int(count)}
        for document, count, *_ in (line.split(" ") for line in numbered_lines(listed))
    ]


def declare_whole_parts(call_tool: Callable[[str, Mapping[str, object]], str], base: Mapping[str, object]) -> None:
    """One part over all files of each repo whose waiting files belong to no part, as an agent declares it."""
    repos = sorted(
        {
            line.split(" ", 1)[0].removeprefix("codebase:").split("/", 1)[0]
            for line in call_tool("atlas_map", base).splitlines()
            if line.endswith(", in no part")
        }
    )
    if repos:
        statements = [{"kind": "part", "ref": f"part:{repo}/all", "prefixes": [""]} for repo in repos]
        call_tool(
            "atlas_declare",
            {
                **base,
                "statements": statements,
                "origin": "the survey",
                "content": "all files",
                "agent": "a",
                "model": "m",
            },
        )


def plan_all(
    call_tool: Callable[[str, Mapping[str, object]], str], base: Mapping[str, object], batch: str = "all"
) -> str:
    """Each waiting document whole, in one batch, after one part is declared over each repo without parts."""
    declare_whole_parts(call_tool, base)
    slices = whole_documents(call_tool("atlas_map", base))
    return call_tool("atlas_plan", {**base, "batches": [{"name": batch, "slices": slices}]})
