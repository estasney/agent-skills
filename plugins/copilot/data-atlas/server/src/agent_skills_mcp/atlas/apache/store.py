"""The shell of the export: it reads the store in one reader transaction and writes the archive."""

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import TypeAdapter
from sqlalchemy import Connection, Select, func, select, union_all

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.apache.archive import archive_bytes
from agent_skills_mcp.atlas.apache.custom import custom_types
from agent_skills_mcp.atlas.apache.gaps import GapReport, gap_report
from agent_skills_mcp.atlas.apache.mapping import AtlasExport, StoredClaim, StoreSnapshot, build_export
from agent_skills_mcp.atlas.apache.typedefs import AtlasRelease, TypeRegistry
from agent_skills_mcp.atlas.apache.validate import CustomAttributeLimits, Failure, validate
from agent_skills_mcp.atlas.claims import Claim, Rejected, State, Upheld, Verdict
from agent_skills_mcp.atlas.refs import GlossaryRef, parse_key
from agent_skills_mcp.atlas.sources import StoredDocument
from agent_skills_mcp.atlas.units import Reader


def parse_glossary_key(key: str) -> GlossaryRef:
    match parse_key(key):
        case GlossaryRef() as glossary:
            return glossary
        case _:
            raise ValueError(f"{key} is not the key of a glossary")


def latest_record_select() -> Select[str]:
    """The time of the latest claim, verdict or reading."""
    times = union_all(
        select(orm.Claim.recorded.label("recorded")),
        select(orm.Verdict.recorded.label("recorded")),
        select(orm.Reading.recorded.label("recorded")),
    ).subquery()
    return select(func.max(times.c.recorded))


def read_snapshot(connection: Connection) -> StoreSnapshot:
    adapter = TypeAdapter[Upheld | Rejected](Verdict)
    verdicts: defaultdict[str, list[Upheld | Rejected]] = defaultdict(list)
    for record in connection.scalars(select(orm.Verdict.record).order_by(orm.Verdict.recorded, orm.Verdict.id)):
        verdict = adapter.validate_json(record)
        verdicts[verdict.claim].append(verdict)
    claims = tuple(
        StoredClaim(
            claim=Claim.model_validate_json(record),
            state=State(state),
            project=project,
            verdicts=tuple(verdicts[claim_id]),
        )
        for claim_id, record, state, project in connection.execute(
            select(orm.Claim.id, orm.Claim.record, orm.Claim.state, orm.Claim.project).order_by(orm.Claim.id)
        )
    )
    documents = tuple(
        StoredDocument(document=document, revision=revision, reader=Reader(reader), about=about)
        for document, revision, reader, about in connection.execute(
            select(orm.Document.document, orm.Document.revision, orm.Document.reader, orm.Document.about).order_by(
                orm.Document.document, orm.Document.revision
            )
        )
    )
    latest = connection.scalar(latest_record_select())
    return StoreSnapshot(
        claims=claims,
        documents=documents,
        default_glossaries={
            project: parse_glossary_key(glossary)
            for project, glossary in connection.execute(
                select(orm.DefaultGlossary.project, orm.DefaultGlossary.glossary).order_by(orm.DefaultGlossary.project)
            )
        },
        latest=None if latest is None else datetime.fromisoformat(latest),
    )


@dataclass(frozen=True)
class Exported:
    """An export of the store, its validation failures and its gap report."""

    export: AtlasExport
    failures: tuple[Failure, ...]
    gaps: GapReport
    registry: TypeRegistry


def export_store(connection: Connection, release: AtlasRelease, limits: CustomAttributeLimits) -> Exported:
    """Read the store and map it. Reads the packaged model files of the release."""
    snapshot = read_snapshot(connection)
    registry = TypeRegistry.of([*release.standard_types(), custom_types()])
    export = build_export(snapshot, release)
    failures = validate(export.entities, export.relationships, registry, limits)
    return Exported(
        export=export, failures=failures, gaps=gap_report(export, failures, snapshot.claims), registry=registry
    )


def write_archive(exported: Exported, path: Path) -> Path:
    """Write the archive at `path`, and the statements not exported beside it as JSON Lines. Returns that file."""
    path.write_bytes(archive_bytes(exported.export, exported.registry))
    listed = path.with_name(f"{path.name}.not-exported.jsonl")
    listed.write_text(
        "".join(
            json.dumps({"claim": entry.claim, "kind": entry.kind, "reason": entry.reason}, sort_keys=True) + "\n"
            for entry in exported.export.not_exported
        ),
        encoding="utf-8",
    )
    return listed
