"""The shell of the export: it reads the store in one reader transaction and writes the archive."""

import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import assert_never

from sqlalchemy import Connection, Select, func, select, union_all

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.apache.archive import archive_bytes
from agent_skills_mcp.atlas.apache.gaps import GapReport, UnreadPart, gap_report
from agent_skills_mcp.atlas.apache.mapping import (
    AtlasExport,
    Chosen,
    ConflictCause,
    InConflict,
    MergeWithoutEffect,
    NotExported,
    NotRecognized,
    OtherGlossary,
    ParentCycle,
    StoredClaim,
    StoreSnapshot,
    Superseded,
    build_export,
)
from agent_skills_mcp.atlas.apache.typedefs import AtlasRelease, TypeRegistry
from agent_skills_mcp.atlas.apache.validate import CustomAttributeLimits, Failure, validate
from agent_skills_mcp.atlas.claims import Found, StoredVerdict, UnrecognizedClaim, stored_claim, stored_verdict
from agent_skills_mcp.atlas.coverage import PartFailed, PartRead, PartSkipped, SourceCoverage, read_coverage, status_of
from agent_skills_mcp.atlas.refs import GlossaryRef, stored_ref
from agent_skills_mcp.atlas.sources import StoredDocument, StoredTurn


def parse_glossary_key(key: str) -> GlossaryRef:
    match stored_ref(key):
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
    verdicts: defaultdict[str, list[StoredVerdict]] = defaultdict(list)
    for claim_id, record in connection.execute(
        select(orm.Verdict.claim, orm.Verdict.record).order_by(orm.Verdict.recorded, orm.Verdict.id)
    ):
        verdicts[claim_id].append(stored_verdict(claim_id, record))
    claims: list[StoredClaim] = []
    unrecognized: list[UnrecognizedClaim] = []
    for claim_id, kind, record, state, project in connection.execute(
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state, orm.Claim.project).order_by(
            orm.Claim.id
        )
    ):
        match stored_claim(claim_id, kind, record, state):
            case Found(claim=claim, state=known):
                claims.append(
                    StoredClaim(claim=claim, state=known, project=project, verdicts=tuple(verdicts[claim_id]))
                )
            case UnrecognizedClaim() as other:
                unrecognized.append(other)
            case _ as unreachable:
                assert_never(unreachable)
    documents = tuple(
        StoredDocument(document=document, revision=revision, kind=kind)
        for document, revision, kind in connection.execute(
            select(orm.Document.document, orm.Document.revision, orm.Document.kind).order_by(
                orm.Document.document, orm.Document.revision
            )
        )
    )
    latest = connection.scalar(latest_record_select())
    return StoreSnapshot(
        claims=tuple(claims),
        unrecognized=tuple(unrecognized),
        documents=documents,
        default_glossaries={
            project: parse_glossary_key(glossary)
            for project, glossary in connection.execute(
                select(orm.DefaultGlossary.project, orm.DefaultGlossary.glossary).order_by(orm.DefaultGlossary.project)
            )
        },
        latest=None if latest is None else datetime.fromisoformat(latest),
        turns=tuple(
            StoredTurn(document, revision, first_line, last_line, person)
            for document, revision, first_line, last_line, person in connection.execute(
                select(
                    orm.Turn.document, orm.Turn.revision, orm.Turn.first_line, orm.Turn.last_line, orm.Turn.person
                ).order_by(orm.Turn.document, orm.Turn.revision, orm.Turn.first_line)
            )
        ),
    )


def unread_parts(coverage: Sequence[SourceCoverage]) -> tuple[UnreadPart, ...]:
    """Each part of a source that the latest read did not read, with its status and reason, in source order."""
    found: list[UnreadPart] = []
    for source in coverage:
        for covered in source.parts:
            match covered:
                case PartRead():
                    pass
                case PartSkipped(part=part, reason=reason) | PartFailed(part=part, reason=reason):
                    found.append(UnreadPart(source.source, part, status_of(covered)[0], reason))
                case _:
                    assert_never(covered)
    return tuple(found)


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
    export = build_export(snapshot, release)
    registry = TypeRegistry.of([*release.standard_types(), export.types])
    failures = validate(export.entities, export.relationships, registry, limits)
    unread = unread_parts(read_coverage(connection, None, None))
    return Exported(
        export=export,
        failures=failures,
        gaps=gap_report(export, failures, snapshot.claims, unread, snapshot.unrecognized),
        registry=registry,
    )


def cause_fields(cause: ConflictCause) -> dict[str, str]:
    """
    What decided a conflict: the selected claim and the step of the single-value choice, the selected claim of the
    standing of a person, a parent cycle, the glossary of the term, or why a merge joined nothing.
    """
    match cause:
        case Chosen(selected=selected, step=step):
            return {"cause": "single-value choice", "selected": selected, "step": step.value}
        case Superseded(selected=selected):
            return {"cause": "standing", "selected": selected}
        case ParentCycle():
            return {"cause": "parent cycle"}
        case OtherGlossary(glossary=glossary):
            return {"cause": "other glossary", "glossary": glossary}
        case MergeWithoutEffect(why=why):
            return {"cause": "merge without effect", "why": why.value}
        case _:
            assert_never(cause)


def not_exported_line(entry: NotExported | InConflict | NotRecognized) -> str:
    """
    One JSON line: the claim, its statement kind and the reason, for a container not in force each missing thing, for
    a conflict what decided it, and for a claim that this code does not recognize its stored record as written.
    """
    fields = {"claim": entry.claim, "kind": entry.kind, "reason": entry.reason.value}
    match entry:
        case NotExported(missing=missing):
            fields |= {"missing": list(missing)} if missing else {}
        case InConflict(cause=cause):
            fields |= cause_fields(cause)
        case NotRecognized(record=record):
            fields |= {"record": record}
        case _:
            assert_never(entry)
    return json.dumps(fields, sort_keys=True) + "\n"


def write_archive(exported: Exported, path: Path) -> Path:
    """Write the archive at `path`, and the statements not exported beside it as JSON Lines. Returns that file."""
    path.write_bytes(archive_bytes(exported.export, exported.registry))
    listed = path.with_name(f"{path.name}.not-exported.jsonl")
    listed.write_text("".join(not_exported_line(entry) for entry in exported.export.not_exported), encoding="utf-8")
    return listed
