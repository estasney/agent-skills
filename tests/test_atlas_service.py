import asyncio
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import TypeAdapter
from sqlalchemy import literal_column, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.base import ClaimId
from agent_skills_mcp.atlas.boundary import Accepted, Refused
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Person,
    Reading,
    Rejected,
    Report,
    Script,
    State,
    Upheld,
    Verdict,
)
from agent_skills_mcp.atlas.declaration import ControlledStatement
from agent_skills_mcp.atlas.index import add_documents, add_records, rules_in_force
from agent_skills_mcp.atlas.ledger import (
    ClaimedTask,
    EndedLease,
    FailedTask,
    LeaseId,
    SupersededTask,
    TaskCount,
    TaskKind,
    TaskState,
)
from agent_skills_mcp.atlas.plan import Batch, Slice
from agent_skills_mcp.atlas.readers import ReaderVersions
from agent_skills_mcp.atlas.refs import CodebaseRef, SystemRef
from agent_skills_mcp.atlas.review import Judged, Judgment
from agent_skills_mcp.atlas.search import ThingIndex, build_paused_stamp, read_database_stamp
from agent_skills_mcp.atlas.service import (
    Assignment,
    AtlasService,
    BuildReset,
    CatalogImported,
    DatasetsAdded,
    Extracted,
    FindingsRefused,
    JudgmentsRecorded,
    Planned,
    Refusal,
    Reviewed,
    SourcesAdded,
    Untracked,
    WrongTask,
)
from agent_skills_mcp.atlas.statements import RuleStatus
from agent_skills_mcp.atlas.submission import Finding
from agent_skills_mcp.atlas.units import document_revision
from agent_skills_mcp.settings import AtlasSettings
from agent_skills_mcp.tools.atlas_build import follow
from tests.atlas_db import Atlases, build_test_project
from tests.atlas_payloads import Payload, concept, dataset, field, parse, rule, rule_scope, system
from tests.atlas_search import FakeThingSearch
from tests.atlas_units import batches_of, code_text, read_by_extractor


def now() -> datetime:
    return datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


def service_settings() -> AtlasSettings:
    return AtlasSettings(lease=timedelta(minutes=10), max_attempts=2)


def open_service(atlas: Path, databases: Atlases) -> AtlasService:
    return AtlasService(
        databases.open_with_project(atlas).writer, service_settings(), build_test_project().id, ReaderVersions()
    )


def person() -> Agent:
    return Agent(kind="agent", name="claude", model="top")


def extractor() -> Agent:
    return Agent(kind="agent", name="atlas-extractor", model="small")


def verifier() -> Agent:
    return Agent(kind="agent", name="atlas-verifier", model="top")


def shop() -> SystemRef:
    return SystemRef.model_validate(system("shop"))


def etl() -> CodebaseRef:
    return CodebaseRef.model_validate({"kind": "codebase", "codebase": "etl"})


def declare(service: AtlasService, *statements: Payload) -> None:
    parsed = TypeAdapter(list[ControlledStatement]).validate_python(list(statements))
    match service.declare(
        dict(enumerate(parsed)), Report(kind="report", origin="the user", content="We run shop."), person(), now()
    ):
        case Accepted():
            pass
        case Refused(problems=problems):
            pytest.fail(f"expected the declarations to be accepted, got {problems}")


def declared_atlas(atlas: Path, databases: Atlases) -> AtlasService:
    """An atlas that declares the system shop, the codebase etl with one part over all its files, and the concept
    customer."""
    service = open_service(atlas, databases)
    declare(
        service,
        {"kind": "system", "ref": system("shop")},
        {"kind": "codebase", "ref": {"kind": "codebase", "codebase": "etl"}},
        {"kind": "part", "ref": "part:etl/all", "prefixes": [""]},
        {"kind": "concept", "ref": concept("customer"), "definition": "A person who buys."},
    )
    return service


def shop_rows() -> str:
    """A table with two columns and a view with its SQL and one column."""
    return rows_text(shop_row_payloads())


def rows_text(rows: list[Payload]) -> str:
    return "\n".join(json.dumps(row) for row in rows) + "\n"


def shop_row_payloads() -> list[Payload]:
    return [
        {"kind": "dataset", "system": "shop", "path": ["crm", "customer"], "description": "One buyer."},
        {"kind": "field", "system": "shop", "path": ["crm", "customer"], "field": "id", "data_type": "integer"},
        {"kind": "field", "system": "shop", "path": ["crm", "customer"], "field": "deleted_at"},
        {
            "kind": "dataset",
            "system": "shop",
            "path": ["crm", "active_customer"],
            "definition": "select id\nfrom crm.customer\nwhere deleted_at is null",
        },
        {"kind": "field", "system": "shop", "path": ["crm", "active_customer"], "field": "id"},
    ]


def imported_atlas(atlas: Path, databases: Atlases) -> AtlasService:
    service = declared_atlas(atlas, databases)
    match service.import_catalog(shop_rows(), now()):
        case CatalogImported():
            return service
        case Refused(problems=problems):
            pytest.fail(f"expected an import, got {problems}")


def plan_all(service: AtlasService) -> int:
    """Each waiting document in its own batch, in windows of at most 40 lines."""
    match service.plan(batches_of(service.unplanned(), max_lines=40)):
        case Planned(tasks=tasks):
            return tasks
        case Refused(problems=problems):
            pytest.fail(f"expected a plan, got {problems}")


def claim_any(service: AtlasService, kind: TaskKind, worker: Agent, at: datetime) -> Assignment | None:
    """Plan what waits, then claim from the first open batch of the kind that gives a task."""
    plan_all(service)
    for batch in service.progress().tasks.batches:
        if batch.kind is kind and (assignment := service.claim_task(kind, batch.batch, worker, at)) is not None:
            return assignment
    return None


def claimed(service: AtlasService, kind: TaskKind, worker: Agent) -> ClaimedTask:
    assignment = claim_any(service, kind, worker, now())
    if assignment is None:
        pytest.fail(f"no {kind} task to claim")
    return assignment.task


def finding(statement: Payload, line: int, quote: str) -> Finding:
    return Finding.model_validate({"statement": statement, "first_line": line, "last_line": line, "quote": quote})


def view_id_from_table() -> Payload:
    return {
        "kind": "derivation",
        "target": field("shop", "crm", "active_customer", "id"),
        "source": field("shop", "crm", "customer", "id"),
        "transformation": "identity",
    }


def view_filter() -> Payload:
    return {
        "kind": "derivation",
        "target": dataset("shop", "crm", "active_customer"),
        "source": field("shop", "crm", "customer", "deleted_at"),
        "transformation": "filter",
    }


def claims_by(service: AtlasService, producer: str) -> list[Claim]:
    with service.writer.connect() as connection:
        rows = connection.scalars(
            select(orm.Claim.record).where(orm.Claim.producer_name == producer).order_by(literal_column("claim.rowid"))
        )
        return [Claim.model_validate_json(row) for row in rows]


def verdicts_by(service: AtlasService, producer: str) -> list[Upheld | Rejected]:
    adapter = TypeAdapter[Upheld | Rejected](Verdict)
    with service.writer.connect() as connection:
        rows = connection.scalars(
            select(orm.Verdict.record).where(orm.Verdict.producer_name == producer).order_by(orm.Verdict.id)
        )
        return [adapter.validate_json(row) for row in rows]


def readings_by(service: AtlasService, producer: str) -> list[Reading]:
    with service.writer.connect() as connection:
        rows = connection.execute(
            select(orm.Reading.id, orm.Reading.document, orm.Reading.revision, orm.Reading.recorded)
            .where(orm.Reading.producer_name == producer)
            .order_by(orm.Reading.id)
        ).all()
        return [
            Reading(
                readers=read_by_extractor(),
                document=document,
                revision=revision,
                producer=Script(kind="script", name=producer),
                recorded=datetime.fromisoformat(recorded),
                kept=tuple(
                    ClaimId(claim)
                    for claim in connection.scalars(
                        select(orm.Kept.claim).where(orm.Kept.reading == reading).order_by(literal_column("kept.rowid"))
                    )
                ),
            )
            for reading, document, revision, recorded in rows
        ]


def customer_declaration() -> Payload:
    return {"kind": "dataset", "ref": dataset("shop", "crm", "customer")}


def extracted(service: AtlasService, findings: list[Finding], lines_without_concept: Sequence[int] = ()) -> None:
    task = claimed(service, TaskKind.extract, extractor())
    match service.submit_findings(task.lease, findings, now(), lines_without_concept):
        case Extracted():
            pass
        case other:
            pytest.fail(f"expected an extraction, got {other}")


def definition_document() -> str:
    return "catalog/shop/definitions/dataset/crm/active_customer.sql"


def test_import_keeps_the_rows_and_definitions_and_plans_their_extraction(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: an atlas that declares the system shop.
    Act: import a rows file with a table and a view, then claim an extract task.
    Assert: the atlas keeps the rows and the view's SQL as documents, a script claims each row, a script reads
    the rows file and the definition, and the only extract task is on the view's SQL and is about the view.
    """
    service = declared_atlas(tmp_path, atlas_databases)

    result = service.import_catalog(shop_rows(), now())
    task = claimed(service, TaskKind.extract, extractor())

    assert result == CatalogImported(claims=6, definitions=1, gone=0)
    assert stored_text(service, "catalog/shop/rows.jsonl") == shop_rows()
    assert stored_text(service, definition_document()) == "select id\nfrom crm.customer\nwhere deleted_at is null\n"
    claims = claims_by(service, "catalog-import")
    assert len(claims) == 6
    assert all(claim.producer == Script(kind="script", name="catalog-import") for claim in claims)
    readings = readings_by(service, "catalog-import")
    assert [(reading.document, reading.revision) for reading in readings] == [
        ("catalog/shop/rows.jsonl", document_revision(shop_rows())),
        (definition_document(), task.unit.revision),
    ]
    assert all(reading.producer == Script(kind="script", name="catalog-import") for reading in readings)
    assert (task.unit.document, task.about) == (definition_document(), "dataset:shop/crm/active_customer")
    assert task.unit.lines == ("select id", "from crm.customer", "where deleted_at is null")


def test_second_import_of_the_same_file_adds_nothing(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: an atlas that imported the shop catalog.
    Act: import the same file again.
    Assert: no claim, reading or task is added.
    """
    service = imported_atlas(tmp_path, atlas_databases)

    again = service.import_catalog(shop_rows(), now() + timedelta(days=1))

    assert again == CatalogImported(claims=0, definitions=1, gone=0)
    assert len(claims_by(service, "catalog-import")) == 6
    assert len(readings_by(service, "catalog-import")) == 2


def test_catalog_imported_as_a_then_b_then_a(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: an atlas that imported catalog A, with a view, and holds an extractor's claim on the view's SQL.
    Act: import catalog B, which lacks the view, then import A again.
    Assert: B keeps the claims of the rows it still has and adds no claim; the view's declaration and the claim
    on the view's SQL are stale after B; after A again no claim is stale, and no task or claim is added.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    extracted(service, [finding(view_id_from_table(), 1, "select id")])
    catalog_b = rows_text(shop_row_payloads()[:3])
    catalog_claims = claims_by(service, "catalog-import")
    view = next(claim for claim in catalog_claims if claim.statement == parse(view_declaration()))
    on_view_sql = only_claim(service, "atlas-extractor")
    of_view = [
        parse(view_declaration()),
        parse({"kind": "field", "ref": field("shop", "crm", "active_customer", "id")}),
    ]
    on_customer = [claim for claim in catalog_claims if claim.statement not in of_view]

    to_b = service.import_catalog(catalog_b, now() + timedelta(days=1))
    after_b = claim_states(service)
    definition_after_b = (tmp_path / definition_document()).exists()
    back_to_a = service.import_catalog(shop_rows(), now() + timedelta(days=2))
    after_a = claim_states(service)

    assert to_b == CatalogImported(claims=0, definitions=0, gone=1)
    assert (after_b[view.id], after_b[on_view_sql.id]) == (State.stale, State.stale)
    assert {after_b[claim.id] for claim in on_customer} == {State.unverified}
    assert not definition_after_b
    assert back_to_a == CatalogImported(claims=0, definitions=1, gone=0)
    assert State.stale not in after_a.values()
    assert len(claims_by(service, "catalog-import")) == 6


def test_catalog_without_one_column_makes_only_the_claims_of_that_column_stale(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: an atlas that imported the shop catalog.
    Act: import the catalog again without the column deleted_at.
    Assert: only the declaration of deleted_at is stale, the rows file gets a reading that keeps the other
    claims, and no claim is added.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    without_column = rows_text([row for row in shop_row_payloads() if row.get("field") != "deleted_at"])
    catalog_claims = claims_by(service, "catalog-import")

    result = service.import_catalog(without_column, now() + timedelta(days=1))
    states = claim_states(service)

    assert result == CatalogImported(claims=0, definitions=1, gone=0)
    assert [claim.statement for claim in catalog_claims if states[claim.id] is State.stale] == [
        parse({"kind": "field", "ref": field("shop", "crm", "customer", "deleted_at")})
    ]
    reading = readings_by(service, "catalog-import")[-1]
    assert (reading.document, len(reading.kept)) == ("catalog/shop/rows.jsonl", 5)


def test_import_for_an_undeclared_system_is_refused(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: an empty atlas.
    Act: import the shop catalog.
    Assert: the import is refused because shop is not declared, and nothing is written.
    """
    service = open_service(tmp_path, atlas_databases)

    result = service.import_catalog(shop_rows(), now())

    assert result == Refused(("system:shop is not declared",))
    assert not (tmp_path / "claims").exists()
    assert not (tmp_path / "catalog").exists()


def test_sources_skip_files_that_are_not_text_or_outside_the_root(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a codebase directory with a text file, a binary file and a link to a file outside it.
    Act: add its SQL files as sources, then claim the extract task.
    Assert: only the text file becomes a task, its document is the codebase key and its path, the task is about
    the codebase, a script reads the file, and the binary file is counted.
    """
    service = declared_atlas(tmp_path / "atlas", atlas_databases)
    root = tmp_path / "etl"
    (root / "jobs").mkdir(parents=True)
    (root / "jobs/load.sql").write_text("select id\nfrom crm.customer\n", encoding="utf-8")
    (root / "jobs/blob.sql").write_bytes(b"\x00\x01")
    (tmp_path / "secret.sql").write_text("select 1\n", encoding="utf-8")
    (root / "jobs/link.sql").symlink_to(tmp_path / "secret.sql")

    result = service.add_sources(etl(), root, ["**/*.sql"], now())
    task = claimed(service, TaskKind.extract, extractor())

    assert result == SourcesAdded(files=1, not_text=1, unreadable=0, gone=0)
    assert (task.unit.document, task.about) == ("codebase:etl/jobs/load.sql", "codebase:etl")
    (reading,) = readings_by(service, "add-sources")
    assert (reading.document, reading.revision, reading.producer) == (
        "codebase:etl/jobs/load.sql",
        task.unit.revision,
        Script(kind="script", name="add-sources"),
    )


def test_deleted_file_goes_stale_only_for_a_call_with_its_pattern(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a SQL file and a note, both added in one call and each with an extracted claim, then the SQL file
    deleted.
    Act: add the notes alone, then the SQL files alone.
    Assert: the call for the notes leaves the SQL file's claim as it was; the call for the SQL files counts the
    file as gone, reads it at the revision of the empty text, and its claim is stale, with the namespace that the
    atlas stated on it as witness.
    """
    service = declared_atlas(tmp_path / "atlas", atlas_databases)
    root = tmp_path / "etl"
    root.mkdir()
    (root / "load.sql").write_text("select id\nfrom crm.customer\n", encoding="utf-8")
    (root / "notes.md").write_text("Buyers are in crm.customer.\n", encoding="utf-8")
    service.add_sources(etl(), root, ["*.sql", "*.md"], now())
    extracted(service, [finding(customer_declaration(), 2, "crm.customer")])
    extracted(service, [finding(customer_declaration(), 1, "crm.customer")])
    (root / "load.sql").unlink()
    before = service.progress().claims[State.stale]

    notes = service.add_sources(etl(), root, ["*.md"], now() + timedelta(hours=1))
    after_notes = service.progress().claims[State.stale]
    sql = service.add_sources(etl(), root, ["*.sql"], now() + timedelta(hours=2))
    after_sql = service.progress().claims[State.stale]

    assert notes == SourcesAdded(files=1, not_text=0, unreadable=0, gone=0)
    assert sql == SourcesAdded(files=0, not_text=0, unreadable=0, gone=1)
    assert (after_notes, after_sql) == (before, before + 2)
    readings = readings_by(service, "add-sources")
    assert (readings[-1].document, readings[-1].revision) == ("codebase:etl/load.sql", document_revision(""))


def test_sources_of_an_undeclared_home_are_refused(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: an empty atlas and a directory with one file.
    Act: add the file as a source of the codebase etl.
    Assert: the call is refused because etl is not declared.
    """
    (tmp_path / "load.sql").write_text("select 1\n", encoding="utf-8")

    result = open_service(tmp_path / "atlas", atlas_databases).add_sources(etl(), tmp_path, ["*.sql"], now())

    assert result == Refused(("codebase:etl is not declared",))


def test_refused_extractions_use_up_the_attempts(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a claimed extract task on the view's SQL, and two attempts per task.
    Act: submit a finding whose quote is not in its line, twice.
    Assert: the first refusal leaves one attempt, the second fails the task, progress lists its problems, and no
    claim of the extractor is written.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = claimed(service, TaskKind.extract, extractor())
    wrong = [finding(view_id_from_table(), 1, "select name")]

    first = service.submit_findings(task.lease, wrong, now())
    second = service.submit_findings(task.lease, wrong, now())
    progress = service.progress()

    problem = "findings.0: the quote is not in lines 1-1: 'select name'"
    assert first == FindingsRefused(accepted=0, problems=(problem,), attempts_left=1, held=0)
    assert second == FindingsRefused(accepted=0, problems=(problem,), attempts_left=0, held=0)
    assert progress.tasks.failed == (FailedTask(task.id, TaskKind.extract, task.unit, (problem,), retryable=True),)
    assert not claims_by(service, "atlas-extractor")


def test_unparsed_submission_costs_an_attempt(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a claimed extract task.
    Act: refuse a submission that did not parse.
    Assert: the task keeps one attempt.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = claimed(service, TaskKind.extract, extractor())

    result = service.refuse(task.lease, ("findings: Input should be a valid list",), {}, 0, now())

    assert result == FindingsRefused(
        accepted=0, problems=("findings: Input should be a valid list",), attempts_left=1, held=0
    )


def test_accepted_extraction_writes_claims_and_no_reading(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a claimed extract task on the view's SQL.
    Act: submit one finding.
    Assert: the claim cites the definition file, the worker writes no reading, and the task is done.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = claimed(service, TaskKind.extract, extractor())

    result = service.submit_findings(task.lease, [finding(view_id_from_table(), 1, "select id")], now())

    assert result == Extracted(claims=1, held=0)
    (claim,) = claims_by(service, "atlas-extractor")
    assert claim.statement == parse(view_id_from_table())
    assert claim.producer == extractor()
    assert not readings_by(service, "atlas-extractor")
    assert TaskCount(TaskKind.extract, TaskState.done, 1) in service.progress().tasks.counts


def test_empty_extraction_completes_the_task(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a claimed extract task.
    Act: submit no findings.
    Assert: the task is done and no claim file of the worker is written.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = claimed(service, TaskKind.extract, extractor())

    result = service.submit_findings(task.lease, [], now())

    assert result == Extracted(claims=0, held=0)
    assert TaskCount(TaskKind.extract, TaskState.done, 1) in service.progress().tasks.counts
    assert not claims_by(service, "atlas-extractor")


def test_submission_after_the_lease_ended_and_another_worker_claimed_is_refused(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: worker A claims the extract task, its lease ends, and worker B claims the task.
    Act: A submits findings, then B submits findings.
    Assert: A's submission is refused as an ended lease and writes nothing; B's submission completes the task.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    first = claimed(service, TaskKind.extract, extractor())
    other = Agent(kind="agent", name="atlas-extractor-b", model="small")
    later = now() + timedelta(minutes=11)
    second = claim_any(service, TaskKind.extract, other, later)
    if second is None:
        pytest.fail("worker B got no task")

    late = service.submit_findings(first.lease, [finding(view_id_from_table(), 1, "select id")], later)
    current = service.submit_findings(second.task.lease, [], later)

    assert late == EndedLease(first.lease, first.id)
    assert not claims_by(service, "atlas-extractor")
    assert current == Extracted(claims=0, held=0)


def test_derivation_from_a_table_with_a_required_rule_needs_a_rule_scope(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: the table customer with a soft-delete rule required on it, and a claimed extract task on the SQL of
    the view that loads from it.
    Act: submit the derivation alone, then together with a scope of the rule that holds on the view.
    Assert: the first submission is refused with a problem that names the rule, its expression, the source and
    the target; the second is accepted, and the rule is then in force on the view as holding, not required.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    declare(
        service,
        {
            "kind": "rule",
            "ref": rule("soft-delete"),
            "description": "Deleted customers stay in the table.",
            "expression": "deleted_at is null",
        },
        rule_scope("soft-delete", dataset("shop", "crm", "customer"), "required"),
    )
    task = claimed(service, TaskKind.extract, extractor())
    derivation = finding(view_id_from_table(), 1, "select id")
    holds = finding(
        rule_scope("soft-delete", dataset("shop", "crm", "active_customer"), "holds"), 3, "where deleted_at is null"
    )

    refused = service.submit_findings(task.lease, [derivation], now())
    accepted = service.submit_findings(task.lease, [derivation, holds], now())
    with service.writer.begin() as index:
        in_force = rules_in_force(index, "dataset:shop/crm/active_customer")

    assert refused == FindingsRefused(
        accepted=0,
        problems=(
            "findings.0: rule:soft-delete [deleted_at is null] is required on dataset:shop/crm/customer, and "
            "dataset:shop/crm/active_customer derives from it: add a rule_scope of this rule on "
            "dataset:shop/crm/active_customer, with status holds if the process applies the rule and required if "
            "it does not",
        ),
        attempts_left=1,
        held=0,
    )
    assert accepted == Extracted(claims=2, held=0)
    assert [(rule_in_force.rule, rule_in_force.status) for rule_in_force in in_force] == [
        ("rule:soft-delete", RuleStatus.holds)
    ]


def test_review_upholds_what_it_reproduces_and_judges_the_rest(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: an extraction of the view's SQL with two claims, and a planned review.
    Act: the verifier reproduces one claim and finds a new name, then rejects the claim it did not reproduce,
    and reviews are planned again.
    Assert: the reproduced claim is upheld, the name is a new claim of the verifier, the other claim is listed
    for judgment and then rejected, progress counts the verdicts, and the verifier's new claim gets no review.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    extracted(
        service, [finding(view_id_from_table(), 1, "select id"), finding(view_filter(), 3, "where deleted_at is null")]
    )
    by_statement = {claim.statement: claim for claim in claims_by(service, "atlas-extractor")}
    filter_claim = by_statement[parse(view_filter())]
    name: Payload = {"kind": "name", "subject": dataset("shop", "crm", "customer"), "name": "crm.customer"}

    planned = service.plan_reviews()
    review = claimed(service, TaskKind.review, verifier())
    reviewed = service.submit_findings(
        review.lease, [finding(view_id_from_table(), 1, "select id"), finding(name, 2, "crm.customer")], now()
    )
    judgments = TypeAdapter(list[Judgment]).validate_python(
        [{"outcome": "rejected", "claim": filter_claim.id, "reason": "wrong_detail"}]
    )
    judged = service.submit_judgments(review.lease, judgments, now())
    progress = service.progress()
    again = service.plan_reviews()

    assert planned.new_tasks == 1
    match reviewed:
        case Reviewed(comparison=comparison):
            assert [verdict.claim for verdict in comparison.upheld] == [by_statement[parse(view_id_from_table())].id]
            assert [claim.statement for claim in comparison.new_claims] == [parse(name)]
            assert comparison.to_judge == (filter_claim,)
        case other:
            pytest.fail(f"expected a review, got {other}")
    assert judged == JudgmentsRecorded(verdicts=1)
    verdicts = verdicts_by(service, "atlas-verifier")
    assert [(verdict.outcome, verdict.claim) for verdict in verdicts] == [
        ("upheld", by_statement[parse(view_id_from_table())].id),
        ("rejected", filter_claim.id),
    ]
    assert (progress.claims[State.upheld], progress.claims[State.rejected]) == (1, 1)
    assert TaskCount(TaskKind.review, TaskState.done, 1) in progress.tasks.counts
    assert again.new_tasks == 0


def test_a_person_decides_a_claim_that_a_verifier_rejected(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: an extractor's claim that a verifier rejected.
    Act: a person records an upheld verdict on it, and a verdict on a claim id that the atlas does not hold.
    Assert: the claim is upheld by the person's verdict, written with a person producer; the unknown id is
    refused.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    extracted(service, [finding(view_filter(), 3, "where deleted_at is null")])
    (claim,) = claims_by(service, "atlas-extractor")
    service.plan_reviews()
    review = claimed(service, TaskKind.review, verifier())
    service.submit_findings(review.lease, [], now())
    service.submit_judgments(
        review.lease,
        TypeAdapter(list[Judgment]).validate_python(
            [{"outcome": "rejected", "claim": claim.id, "reason": "not_stated"}]
        ),
        now(),
    )
    jane = Person(kind="person", name="jane-doe")

    decided = service.record_verdicts(
        TypeAdapter(list[Judgment]).validate_python([{"outcome": "upheld", "claim": claim.id, "method": "stated"}]),
        jane,
        now() + timedelta(hours=1),
    )
    unknown = service.record_verdicts(
        TypeAdapter(list[Judgment]).validate_python(
            [{"outcome": "rejected", "claim": "c-0000000000000000", "reason": "not_stated"}]
        ),
        jane,
        now(),
    )
    claims = service.progress().claims

    match decided:
        case Judged(verdicts=(verdict,)):
            assert (verdict.outcome, verdict.producer) == ("upheld", jane)
        case other:
            pytest.fail(f"expected one verdict, got {other}")
    assert (claims[State.upheld], claims[State.rejected]) == (1, 0)
    assert unknown == Refused(("judgments.0: c-0000000000000000 is not a claim of the atlas",))
    assert len(verdicts_by(service, "jane-doe")) == 1


def test_judgments_that_miss_a_listed_claim_are_refused(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a review task that waits for the judgment of one claim.
    Act: submit no judgment.
    Assert: the submission is refused and names the claim.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    extracted(service, [finding(view_filter(), 3, "where deleted_at is null")])
    service.plan_reviews()
    review = claimed(service, TaskKind.review, verifier())
    service.submit_findings(review.lease, [], now())
    (claim,) = claims_by(service, "atlas-extractor")

    result = service.submit_judgments(review.lease, [], now())

    assert result == Refusal(problems=(f"{claim.id} has no judgment",), attempts_left=1)


def test_submission_to_a_task_in_another_stage_is_refused(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a claimed extract task.
    Act: submit judgments for it, and findings for a task that does not exist.
    Assert: both name the task and its stage, and cost no attempt.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = claimed(service, TaskKind.extract, extractor())

    judgments = service.submit_judgments(task.lease, [], now())
    unknown = service.submit_findings(LeaseId(99), [], now())

    assert judgments == WrongTask(task.lease, task)
    assert unknown == WrongTask(LeaseId(99), None)


def test_datasets_are_rendered_with_their_fields(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: an atlas that imported the shop catalog and finished the extraction of the view's SQL.
    Act: add the datasets of shop, then claim the next extract task.
    Assert: each dataset is one task, whose document is the dataset key and whose lines name its fields; the
    result lists the system that the lines name and the other declared things with every concept, and does not
    repeat the rendered view with its field.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    extracted(service, [])

    result = service.add_datasets(shop(), now())
    assignment = claim_any(service, TaskKind.extract, extractor(), now())

    assert result == DatasetsAdded(datasets=2, gone=0)
    match assignment:
        case Assignment(task=task, declared=declared, datasets=datasets, left_out=left_out):
            assert (task.unit.document, task.about) == ("dataset:shop/crm/active_customer",) * 2
            assert task.unit.lines == ("dataset:shop/crm/active_customer", "field:shop/crm/active_customer/id")
            assert declared == ("system:shop", "codebase:etl", "concept:customer")
            assert datasets == ()
            assert left_out == 0
        case None:
            pytest.fail("no dataset task to claim")


def test_the_list_of_declared_things_is_bounded(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: the shop catalog imported into an atlas that lists at most two keys per task.
    Act: claim the extract task on the view's SQL.
    Assert: two keys are listed and the result counts the keys left out.
    """
    imported_atlas(tmp_path, atlas_databases)
    service = AtlasService(
        atlas_databases.open_with_project(tmp_path).writer,
        service_settings().model_copy(update={"listed_keys": 2}),
        build_test_project().id,
        ReaderVersions(),
    )

    assignment = claim_any(service, TaskKind.extract, extractor(), now())

    match assignment:
        case Assignment(declared=declared, datasets=datasets, left_out=left_out):
            assert len(declared) + sum(1 + len(dataset.fields) for dataset in datasets) == 2
            assert left_out > 0
        case None:
            pytest.fail("no task to claim")


def view_declaration() -> Payload:
    return {"kind": "dataset", "ref": dataset("shop", "crm", "active_customer")}


def stored_text(service: AtlasService, document: str) -> str:
    with service.writer.connect() as connection:
        return (
            connection.scalars(
                select(orm.Document.text)
                .join(
                    orm.Reading,
                    (orm.Reading.document == orm.Document.document) & (orm.Reading.revision == orm.Document.revision),
                )
                .where(orm.Document.document == document)
                .order_by(orm.Reading.id.desc())
            ).first()
            or ""
        )


def only_claim(service: AtlasService, producer: str) -> Claim:
    (claim,) = claims_by(service, producer)
    return claim


def claim_states(service: AtlasService) -> dict[str, State]:
    """The state of each claim that the index holds, by id."""
    with service.writer.begin() as index:
        return {claim_id: State(state) for claim_id, state in index.execute(select(orm.Claim.id, orm.Claim.state))}


def load_sql(select_line: str) -> str:
    return f"-- soft delete: rows with deleted_at set are gone\n{select_line}\nfrom crm.customer\nwhere deleted_at is null\n"


def soft_delete_rule() -> Payload:
    return {"kind": "rule", "ref": rule("soft-delete"), "description": "rows with deleted_at set are gone"}


def soft_delete_required() -> Payload:
    return rule_scope("soft-delete", dataset("shop", "crm", "customer"), "required")


def id_declaration() -> Payload:
    return {"kind": "field", "ref": field("shop", "crm", "customer", "id")}


def load_findings() -> list[Finding]:
    """What the extractor reads in `load_sql("select id")`: one claim on each of the lines 1 to 3."""
    return [
        finding(soft_delete_rule(), 1, "soft delete"),
        finding(soft_delete_required(), 1, "rows with deleted_at set are gone"),
        finding(id_declaration(), 2, "select id"),
        finding(customer_declaration(), 3, "crm.customer"),
    ]


@dataclass(frozen=True)
class LoadClaims:
    """The extractor's claims on the first revision of load.sql."""

    rule: Claim
    scope: Claim
    id: Claim
    customer: Claim


def sourced_atlas(tmp_path: Path, databases: Atlases) -> tuple[AtlasService, LoadClaims]:
    """An atlas with the source file etl/load.sql, extracted into one claim per finding of `load_findings`."""
    service = declared_atlas(tmp_path / "atlas", databases)
    (tmp_path / "etl").mkdir()
    (tmp_path / "etl/load.sql").write_text(load_sql("select id"), encoding="utf-8")
    service.add_sources(etl(), tmp_path / "etl", ["*.sql"], now())
    extracted(service, load_findings())
    rule_claim, scope, id_claim, customer = claims_by(service, "atlas-extractor")
    return service, LoadClaims(rule=rule_claim, scope=scope, id=id_claim, customer=customer)


def line_two_changed(service: AtlasService, tmp_path: Path) -> SourcesAdded | Refused:
    """Line 2 of load.sql no longer holds the quote "select id". Lines 1 and 3 stay as they were."""
    (tmp_path / "etl/load.sql").write_text(load_sql("select customer_id"), encoding="utf-8")
    return service.add_sources(etl(), tmp_path / "etl", ["*.sql"], now() + timedelta(hours=1))


def statement_rows(service: AtlasService) -> tuple[list[tuple[str, str]], list[str]]:
    """The declared things with the claim of each, and the claims of the rule scopes."""
    with service.writer.begin() as index:
        things = [
            (key, claim) for key, claim in index.execute(select(orm.Thing.key, orm.Thing.claim).order_by(orm.Thing.key))
        ]
        scopes = list(index.scalars(select(orm.RuleScope.claim)))
    return things, scopes


def judgments_of(payloads: list[Payload]) -> list[Judgment]:
    return TypeAdapter(list[Judgment]).validate_python(payloads)


def test_changed_line_makes_only_its_claim_stale(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a source file with one claim on each of three lines, each upheld by a verifier that reproduced it.
    Act: change line 2 and add the file again.
    Assert: the claim on line 2 is stale; the claims on lines 1 and 3 keep their state, their verdicts and their
    rows in the statement tables; the reading keeps them; progress counts them as upheld; one task is planned.
    """
    service, claims = sourced_atlas(tmp_path, atlas_databases)
    service.plan_reviews()
    review = claimed(service, TaskKind.review, verifier())
    service.submit_findings(review.lease, load_findings(), now())
    things_before, scopes_before = statement_rows(service)

    again = line_two_changed(service, tmp_path)
    states = claim_states(service)
    things_after, scopes_after = statement_rows(service)

    assert again == SourcesAdded(files=1, not_text=0, unreadable=0, gone=0)
    assert states[claims.id.id] is State.stale
    assert {states[claim.id] for claim in (claims.rule, claims.scope, claims.customer)} == {State.upheld}
    assert len(verdicts_by(service, "atlas-verifier")) == 4
    assert things_after == [thing for thing in things_before if thing[0] != "field:shop/crm/customer/id"]
    assert scopes_after == scopes_before == [claims.scope.id]
    reading = readings_by(service, "add-sources")[-1]
    assert set(reading.kept) == {claims.rule.id, claims.scope.id, claims.customer.id}
    counted = service.progress().claims
    assert (counted[State.upheld], counted[State.stale]) == (3, 1)


def test_required_rule_stays_in_force_after_an_unrelated_edit(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a source file whose first line states a rule that is required on the table customer.
    Act: change line 2 of the file and add it again.
    Assert: the rule is still required on customer.
    """
    service, _ = sourced_atlas(tmp_path, atlas_databases)

    line_two_changed(service, tmp_path)
    with service.writer.begin() as index:
        in_force = rules_in_force(index, "dataset:shop/crm/customer")

    assert [(rule.rule, rule.status) for rule in in_force] == [("rule:soft-delete", RuleStatus.required)]


def test_person_upheld_verdict_survives_an_unrelated_edit(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a source file whose rule scope a person upheld.
    Act: change line 2 of the file and add it again.
    Assert: the rule scope is still upheld.
    """
    service, claims = sourced_atlas(tmp_path, atlas_databases)
    service.record_verdicts(
        judgments_of([{"outcome": "upheld", "claim": claims.scope.id, "method": "stated"}]),
        Person(kind="person", name="jane-doe"),
        now(),
    )

    line_two_changed(service, tmp_path)

    assert claim_states(service)[claims.scope.id] is State.upheld


def test_rejected_claim_stays_rejected_when_its_file_changes_or_goes(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a source file with a claim on line 2 that a person rejected.
    Act: change line 2 and add the file again, then delete the file and add it again.
    Assert: the claim is rejected after each step, while the other claims go stale when the file is gone.
    """
    service, claims = sourced_atlas(tmp_path, atlas_databases)
    service.record_verdicts(
        judgments_of([{"outcome": "rejected", "claim": claims.id.id, "reason": "not_stated"}]),
        Person(kind="person", name="jane-doe"),
        now(),
    )

    line_two_changed(service, tmp_path)
    after_change = claim_states(service)
    (tmp_path / "etl/load.sql").unlink()
    gone = service.add_sources(etl(), tmp_path / "etl", ["*.sql"], now() + timedelta(hours=2))
    after_delete = claim_states(service)

    assert after_change[claims.id.id] is State.rejected
    assert gone == SourcesAdded(files=0, not_text=0, unreadable=0, gone=1)
    assert after_delete[claims.id.id] is State.rejected
    assert {after_delete[claim.id] for claim in (claims.rule, claims.scope, claims.customer)} == {State.stale}


def test_second_extraction_of_a_changed_file_adds_no_copy_of_a_kept_claim(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: a source file with claims, whose line 2 changed and which was added again.
    Act: extract the new revision with the statements of the kept claims and one new statement.
    Assert: only the new statement becomes a claim, and the answer counts the kept statements as held and names no
    container, because the namespace that the atlas stated is in force.
    """
    service, _ = sourced_atlas(tmp_path, atlas_databases)
    line_two_changed(service, tmp_path)
    customer_id: Payload = {"kind": "field", "ref": field("shop", "crm", "customer", "customer_id")}
    task = claimed(service, TaskKind.extract, extractor())

    result = service.submit_findings(
        task.lease, [*load_findings()[:2], finding(customer_id, 2, "customer_id"), load_findings()[3]], now()
    )

    assert result == Extracted(claims=1, held=3)
    written = claims_by(service, "atlas-extractor")
    assert [claim.statement for claim in written[4:]] == [parse(customer_id)]


def test_review_after_a_refresh_upholds_a_kept_claim(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a source file with unverified claims, whose line 2 changed, added again and extracted again.
    Act: plan reviews, and the verifier reproduces the declaration of customer in the new revision.
    Assert: one review is planned, on the new revision; the kept claim on customer is upheld, and the other kept
    claims go to judgment; the stale claim takes no part.
    """
    service, claims = sourced_atlas(tmp_path, atlas_databases)
    line_two_changed(service, tmp_path)
    extracted(service, [])

    planned = service.plan_reviews()
    review = claimed(service, TaskKind.review, verifier())
    reviewed = service.submit_findings(review.lease, [finding(customer_declaration(), 3, "crm.customer")], now())

    assert (planned.new_tasks, planned.unknown_units) == (1, 0)
    assert review.unit.revision == document_revision(load_sql("select customer_id"))
    match reviewed:
        case Reviewed(comparison=comparison):
            assert [verdict.claim for verdict in comparison.upheld] == [claims.customer.id]
            assert comparison.new_claims == ()
            assert {claim.id for claim in comparison.to_judge} == {claims.rule.id, claims.scope.id}
        case other:
            pytest.fail(f"expected a review, got {other}")
    assert claim_states(service)[claims.customer.id] is State.upheld


def test_verifier_does_not_uphold_its_own_claim_in_a_second_lease(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a review whose verifier reproduced one claim, found a new statement and left the rest to judgment,
    and whose lease then ended.
    Act: the same verifier claims the review again and submits the same findings.
    Assert: the verifier's own claim gets no verdict and no copy, and stays unverified; the claims it did not
    reproduce go to judgment again.
    """
    service, claims = sourced_atlas(tmp_path, atlas_databases)
    name: Payload = {"kind": "name", "subject": dataset("shop", "crm", "customer"), "name": "crm.customer"}
    findings = [finding(customer_declaration(), 3, "crm.customer"), finding(name, 3, "crm.customer")]
    service.plan_reviews()
    first = claimed(service, TaskKind.review, verifier())
    service.submit_findings(first.lease, findings, now())
    later = now() + timedelta(minutes=11)

    second = claim_any(service, TaskKind.review, verifier(), later)
    if second is None:
        pytest.fail("the verifier got no task")
    reviewed = service.submit_findings(second.task.lease, findings, later)

    own = only_claim(service, "atlas-verifier")
    assert second.task.id == first.id
    match reviewed:
        case Reviewed(comparison=comparison):
            assert (comparison.upheld, comparison.new_claims) == ((), ())
            assert {claim.id for claim in comparison.to_judge} == {claims.rule.id, claims.scope.id, claims.id.id}
        case other:
            pytest.fail(f"expected a review, got {other}")
    verdicts = verdicts_by(service, "atlas-verifier")
    assert [verdict.claim for verdict in verdicts] == [claims.customer.id]
    assert claim_states(service)[own.id] is State.unverified


def test_new_rendering_keeps_the_meaning_of_an_unchanged_field(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: the rendering of the table customer, with a meaning claim on the line of the field id.
    Act: a person describes the field deleted_at, and the datasets are added again.
    Assert: the rendering is a new revision, and the meaning claim stays unverified.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    extracted(service, [])
    service.add_datasets(shop(), now())
    extracted(service, [], (2,))
    task = claimed(service, TaskKind.extract, extractor())
    id_line = next(
        number
        for number, line in enumerate(task.unit.lines, start=task.unit.first_line)
        if line.startswith("field:shop/crm/customer/id")
    )
    meaning: Payload = {
        "kind": "meaning",
        "asset": field("shop", "crm", "customer", "id"),
        "concept": concept("customer"),
        "match": "exact",
    }
    service.submit_findings(task.lease, [finding(meaning, id_line, "field:shop/crm/customer/id")], now())
    claim = only_claim(service, "atlas-extractor")
    declare(
        service,
        {"kind": "description", "subject": field("shop", "crm", "customer", "deleted_at"), "text": "When it left."},
    )

    again = service.add_datasets(shop(), now() + timedelta(hours=1))

    assert again == DatasetsAdded(datasets=2, gone=0)
    assert claim_states(service)[claim.id] is State.unverified


def rendering_task(service: AtlasService) -> ClaimedTask:
    """The extract task of the rendering of the view active_customer: line 1 names the view, line 2 its field id."""
    extracted(service, [])
    service.add_datasets(shop(), now())
    task = claimed(service, TaskKind.extract, extractor())
    if task.unit.lines != ("dataset:shop/crm/active_customer", "field:shop/crm/active_customer/id"):
        pytest.fail(f"expected the rendering of the view, got {task.unit.lines}")
    return task


def active_customer_id_meaning() -> Payload:
    return {
        "kind": "meaning",
        "asset": field("shop", "crm", "active_customer", "id"),
        "concept": concept("customer"),
        "match": "exact",
    }


def test_rendering_keeps_only_its_meanings_and_notes_what_it_left_out(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: the extract task of the rendering of a view.
    Act: submit a meaning of its field, a declaration of that field and a description of the view.
    Assert: the task is done with the meaning as its only claim, no attempt is used, and the result notes that two
    findings were left out because a rendering gives only meanings.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = rendering_task(service)
    field_line = "field:shop/crm/active_customer/id"
    findings = [
        finding(active_customer_id_meaning(), 2, field_line),
        finding(
            {"kind": "field", "ref": field("shop", "crm", "active_customer", "id"), "data_type": "integer"},
            2,
            field_line,
        ),
        finding(
            {"kind": "description", "subject": dataset("shop", "crm", "active_customer"), "text": "Buyers who stay."},
            1,
            "dataset:shop/crm/active_customer",
        ),
    ]

    result = service.submit_findings(task.lease, findings, now())

    match result:
        case Extracted(claims=1, held=0, dropped=0, notes=(note,)):
            assert note.startswith(
                "note: 2 findings were left out, because a rendering of a dataset gives only meanings"
            )
        case other:
            pytest.fail(f"expected an extraction with one claim and one note, got {other}")
    assert [claim.statement for claim in claims_by(service, "atlas-extractor")] == [parse(active_customer_id_meaning())]
    assert TaskCount(TaskKind.extract, TaskState.done, 2) in service.progress().tasks.counts


def test_rendering_whose_findings_are_all_left_out_ends_with_no_finding(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: the extract task of the rendering of a view.
    Act: submit only a description of the view, with the line of its field as a line without a concept.
    Assert: the submission is accepted with no claim and one note, and the task is done as a task with no finding.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = rendering_task(service)
    description = finding(
        {"kind": "description", "subject": dataset("shop", "crm", "active_customer"), "text": "Buyers who stay."},
        1,
        "dataset:shop/crm/active_customer",
    )

    result = service.submit_findings(task.lease, [description], now(), (2,))

    match result:
        case Extracted(claims=0, held=0, dropped=0, notes=(note,)):
            assert note.startswith("note: 1 findings were left out")
        case other:
            pytest.fail(f"expected an extraction with no claim and one note, got {other}")
    assert not claims_by(service, "atlas-extractor")
    assert TaskCount(TaskKind.extract, TaskState.done, 2) in service.progress().tasks.counts


def test_code_file_keeps_its_field_declaration(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: the shop catalog and a code file of the codebase etl that adds a column to the customer table.
    Act: submit the declaration of that column for the extract task of the file.
    Assert: the declaration is a claim of the extractor, and the result notes nothing left out.
    """
    service = imported_atlas(tmp_path / "atlas", atlas_databases)
    extracted(service, [])
    root = tmp_path / "etl"
    root.mkdir()
    (root / "add.sql").write_text("alter table crm.customer add column email text\n", encoding="utf-8")
    service.add_sources(etl(), root, ["*.sql"], now())
    task = claimed(service, TaskKind.extract, extractor())
    email: Payload = {"kind": "field", "ref": field("shop", "crm", "customer", "email"), "data_type": "text"}

    result = service.submit_findings(task.lease, [finding(email, 1, "add column email text")], now())

    assert task.unit.document == "codebase:etl/add.sql"
    match result:
        case Extracted(claims=1, held=0, dropped=0, notes=notes):
            assert not [note for note in notes if "left out" in note]
        case other:
            pytest.fail(f"expected an extraction with one claim, got {other}")
    assert [claim.statement for claim in claims_by(service, "atlas-extractor")] == [parse(email)]


def customer_rendering_task(service: AtlasService) -> ClaimedTask:
    """
    The extract task of the rendering of the table customer: line 1 names the table, line 2 its field deleted_at,
    line 3 its field id. The rendering of the view before it ends with its field line as a line without a concept.
    """
    extracted(service, [])
    service.add_datasets(shop(), now())
    extracted(service, [], (2,))
    task = claimed(service, TaskKind.extract, extractor())
    if [line.split(" ", 1)[0] for line in task.unit.lines] != [
        "dataset:shop/crm/customer",
        "field:shop/crm/customer/deleted_at",
        "field:shop/crm/customer/id",
    ]:
        pytest.fail(f"expected the rendering of the table, got {task.unit.lines}")
    return task


def customer_id_meaning() -> Payload:
    return {
        "kind": "meaning",
        "asset": field("shop", "crm", "customer", "id"),
        "concept": concept("customer"),
        "match": "exact",
    }


def test_rendering_with_a_meaning_and_the_lines_of_the_other_fields_ends_the_task(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: the extract task of the rendering of a table with two fields.
    Act: submit a meaning of the field id, and the line of the field deleted_at as a line without a concept.
    Assert: the meaning is accepted and the task is done.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = customer_rendering_task(service)

    result = service.submit_findings(
        task.lease, [finding(customer_id_meaning(), 3, "field:shop/crm/customer/id")], now(), (2,)
    )

    match result:
        case Extracted(claims=1):
            pass
        case other:
            pytest.fail(f"expected an extraction with one claim, got {other}")
    assert TaskCount(TaskKind.extract, TaskState.done, 3) in service.progress().tasks.counts


def test_rendering_that_leaves_a_field_without_an_answer_keeps_its_meaning_and_is_refused(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: the extract task of the rendering of a table with two fields.
    Act: submit a meaning of the field id only, then submit the line of the field deleted_at.
    Assert: the first submission keeps the meaning, is refused with the key of the field deleted_at and uses one
    attempt; the second ends the task, and the meaning answers its field there as a claim in force.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = customer_rendering_task(service)

    first = service.submit_findings(
        task.lease, [finding(customer_id_meaning(), 3, "field:shop/crm/customer/id")], now()
    )
    second = service.submit_findings(task.lease, [], now(), (2,))

    match first:
        case FindingsRefused(accepted=1, problems=(problem,), attempts_left=1):
            assert "line 2 field:shop/crm/customer/deleted_at" in problem
            assert "field:shop/crm/customer/id" not in problem
            assert "lines_without_concept" in problem
        case other:
            pytest.fail(f"expected a refusal that keeps the meaning, got {other}")
    match second:
        case Extracted():
            pass
        case other:
            pytest.fail(f"expected an extraction, got {other}")
    assert [claim.statement for claim in claims_by(service, "atlas-extractor")] == [parse(customer_id_meaning())]
    assert TaskCount(TaskKind.extract, TaskState.done, 3) in service.progress().tasks.counts


def test_field_with_a_meaning_claim_in_force_needs_no_answer(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: the SQL of the view states that its field id means the concept customer.
    Act: submit no finding and no line for the extract task of the rendering of the view.
    Assert: the task is done.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    extracted(service, [finding(active_customer_id_meaning(), 1, "select id")])
    service.add_datasets(shop(), now())
    task = claimed(service, TaskKind.extract, extractor())

    result = service.submit_findings(task.lease, [], now())

    assert task.unit.lines == ("dataset:shop/crm/active_customer", "field:shop/crm/active_customer/id")
    match result:
        case Extracted(claims=0):
            pass
        case other:
            pytest.fail(f"expected an extraction, got {other}")


def test_lines_without_concept_that_do_not_answer_a_field_line_are_refused(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: the extract task of the rendering of a view with its field id on line 2.
    Act: submit a meaning of the field id, with line 1, which names the view, and line 2 as lines without a concept.
    Assert: the submission is refused with one problem line that names line 1 as not a field line, and one that
    says that line 2 has a meaning in the same submission.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = rendering_task(service)

    result = service.submit_findings(
        task.lease, [finding(active_customer_id_meaning(), 2, "field:shop/crm/active_customer/id")], now(), (1, 2)
    )

    match result:
        case FindingsRefused(accepted=1, problems=problems, attempts_left=1):
            assert problems == (
                "lines_without_concept: line 1 is not a field line of the unit: list only the line numbers of field "
                "lines",
                "lines_without_concept: line 2 renders field:shop/crm/active_customer/id, which has a meaning in this "
                "submission: the two answers contradict each other, so keep one",
            )
        case other:
            pytest.fail(f"expected a refusal, got {other}")


def test_lines_without_concept_on_a_code_unit_are_refused(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: the extract task of the SQL of a view.
    Act: submit no finding, with line 1 as a line without a concept.
    Assert: the submission is refused with a problem line that says that only a rendering takes the argument.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = claimed(service, TaskKind.extract, extractor())

    result = service.submit_findings(task.lease, [], now(), (1,))

    assert task.unit.document == definition_document()
    match result:
        case FindingsRefused(problems=problems, attempts_left=1):
            assert problems == ("lines_without_concept: only a unit of a dataset rendering takes it, so leave it out",)
        case other:
            pytest.fail(f"expected a refusal, got {other}")


def test_review_of_a_rendering_needs_no_answer_for_a_field_line(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: the rendering of a table with two fields, extracted with a meaning of the field id and the line of the
    field deleted_at, and a planned review.
    Act: the verifier submits the meaning again and no line without a concept.
    Assert: the review upholds the meaning: the field deleted_at needs no answer in a review.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = customer_rendering_task(service)
    meaning = finding(customer_id_meaning(), 3, "field:shop/crm/customer/id")
    service.submit_findings(task.lease, [meaning], now(), (2,))
    service.plan_reviews()
    review = claimed(service, TaskKind.review, verifier())

    result = service.submit_findings(review.lease, [meaning], now())

    match result:
        case Reviewed(comparison=comparison):
            assert len(comparison.upheld) == 1
        case other:
            pytest.fail(f"expected a review, got {other}")


def test_file_task_lists_only_the_concepts_that_its_text_names(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a codebase with one file that names no concept and one that names the concept customer.
    Act: two extractors claim the extract task of each file.
    Assert: both list the system and the codebase, and only the second lists the concept.
    """
    service = declared_atlas(tmp_path / "atlas", atlas_databases)
    root = tmp_path / "etl"
    root.mkdir()
    (root / "a.sql").write_text("delete from staging.batch\n", encoding="utf-8")
    (root / "b.sql").write_text("-- one row per customer\nselect 1\n", encoding="utf-8")
    service.add_sources(etl(), root, ["*.sql"], now())

    listed = [
        claim_any(service, TaskKind.extract, Agent(kind="agent", name="atlas-extractor", model=model), now())
        for model in ("small", "mid")
    ]

    assert [(assignment.task.unit.document, assignment.declared) for assignment in listed if assignment] == [
        ("codebase:etl/a.sql", ("codebase:etl", "system:shop")),
        ("codebase:etl/b.sql", ("concept:customer", "codebase:etl", "system:shop")),
    ]


def test_refusal_of_a_partly_parsed_submission_checks_the_findings_that_parse(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: a claimed extract task of the view's SQL, a problem of a finding that did not parse, and a second
    finding that parsed but quotes text that the unit does not hold.
    Act: refuse the submission.
    Assert: the refusal lists the problem of each finding, under its position, and costs one attempt.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = claimed(service, TaskKind.extract, extractor())
    unparsed = "findings.0.statement: Input tag 'copy' does not match any of the expected tags"

    result = service.refuse(task.lease, (unparsed,), {1: finding(view_id_from_table(), 1, "select name")}, 1, now())

    assert result == FindingsRefused(
        accepted=0,
        problems=(unparsed, "findings.1: the quote is not in lines 1-1: 'select name'"),
        attempts_left=1,
        held=0,
    )


def test_dropped_column_whose_name_another_table_has_goes_stale(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: an atlas that imported the shop catalog, where a table and a view both have a column id.
    Act: import the catalog again without the view's column id.
    Assert: the declaration of the view's id is stale, and the table's id stays unverified.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    view_id = parse({"kind": "field", "ref": field("shop", "crm", "active_customer", "id")})
    table_id = parse({"kind": "field", "ref": field("shop", "crm", "customer", "id"), "data_type": "integer"})
    without_column = rows_text(
        [
            row
            for row in shop_row_payloads()
            if not (row["kind"] == "field" and row["path"] == ["crm", "active_customer"])
        ]
    )
    catalog_claims = claims_by(service, "catalog-import")

    service.import_catalog(without_column, now() + timedelta(days=1))
    states = claim_states(service)

    assert [
        states[claim.id]
        for statement in (view_id, table_id)
        for claim in catalog_claims
        if claim.statement == statement
    ] == [State.stale, State.unverified]


def test_claims_of_a_restored_file_come_back(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a source file whose line 2 changed, so that the new revision keeps three of its four claims.
    Act: delete the file and add the sources, then restore the same file and add the sources again.
    Assert: the three claims go stale with the file and come back with it, since their quotes came back; the
    claim whose quote the restored file lacks stays stale.
    """
    service, claims = sourced_atlas(tmp_path, atlas_databases)
    line_two_changed(service, tmp_path)
    changed = (tmp_path / "etl/load.sql").read_text(encoding="utf-8")
    kept = (claims.rule.id, claims.scope.id, claims.customer.id)

    (tmp_path / "etl/load.sql").unlink()
    service.add_sources(etl(), tmp_path / "etl", ["*.sql"], now() + timedelta(hours=2))
    gone = claim_states(service)
    (tmp_path / "etl/load.sql").write_text(changed, encoding="utf-8")
    service.add_sources(etl(), tmp_path / "etl", ["*.sql"], now() + timedelta(hours=3))
    restored = claim_states(service)

    assert [gone[claim_id] for claim_id in kept] == [State.stale] * 3
    assert [restored[claim_id] for claim_id in kept] == [State.unverified] * 3
    assert restored[claims.id.id] is State.stale


def test_returning_revision_keeps_one_claim_per_statement(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a claim that declares customer.id on line 2 of a source file. Line 2 changes, which makes the claim
    stale, and a second claim states the same declaration with a quote from line 3, which both revisions hold.
    Act: restore the first revision and add the sources again.
    Assert: the first claim is in force again, and the reading does not keep the second claim, so one claim holds
    the statement.
    """
    service, claims = sourced_atlas(tmp_path, atlas_databases)
    line_two_changed(service, tmp_path)
    extracted(service, [finding(id_declaration(), 3, "from crm.customer")])
    second = claims_by(service, "atlas-extractor")[-1]

    (tmp_path / "etl/load.sql").write_text(load_sql("select id"), encoding="utf-8")
    service.add_sources(etl(), tmp_path / "etl", ["*.sql"], now() + timedelta(hours=2))
    states = claim_states(service)
    things, _ = statement_rows(service)

    assert second.statement == claims.id.statement
    assert (states[claims.id.id], states[second.id]) == (State.unverified, State.stale)
    assert ("field:shop/crm/customer/id", claims.id.id) in things


def test_rejected_claim_is_not_kept_and_its_statement_is_not_claimed_again(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: a source file whose claim on line 3, the declaration of customer, a person rejected.
    Act: change line 2 and add the file again, then extract the new revision with the rejected statement on the
    unchanged line 3.
    Assert: the new reading does not keep the rejected claim, which stays rejected; the extraction adds no claim and
    counts the finding as held, because the rejected claim's quote is still in the unit.
    """
    service, claims = sourced_atlas(tmp_path, atlas_databases)
    service.record_verdicts(
        judgments_of([{"outcome": "rejected", "claim": claims.customer.id, "reason": "not_stated"}]),
        Person(kind="person", name="jane-doe"),
        now(),
    )

    line_two_changed(service, tmp_path)
    task = claimed(service, TaskKind.extract, extractor())
    result = service.submit_findings(task.lease, [finding(customer_declaration(), 3, "from crm.customer")], now())

    reading = readings_by(service, "add-sources")[-1]
    assert set(reading.kept) == {claims.rule.id, claims.scope.id}
    assert claim_states(service)[claims.customer.id] is State.rejected
    assert result == Extracted(claims=0, held=1)


def repeated_quote_lines(first: str) -> str:
    """Sixty lines, two units of forty and twenty lines, with the same text on line 5 and on line 50."""
    lines = [first, *(f"line {number}" for number in range(2, 61))]
    lines[4] = lines[49] = "where deleted_at is null"
    return "\n".join(lines) + "\n"


def test_kept_claim_whose_quote_occurs_in_two_units_is_reviewed_once(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a source file of two units with a claim on line 5, whose quote line 50 repeats. Line 1 changes, so the
    new revision keeps the claim, and both new units are extracted without findings.
    Act: plan reviews, and claim the review task.
    Assert: one review task, on the first unit of the new revision, the unit that the claim belongs to.
    """
    service = declared_atlas(tmp_path / "atlas", atlas_databases)
    root = tmp_path / "etl"
    root.mkdir()
    (root / "load.sql").write_text(repeated_quote_lines("-- revision one"), encoding="utf-8")
    service.add_sources(etl(), root, ["*.sql"], now())
    extracted(service, [finding(soft_delete_rule(), 5, "where deleted_at is null")])
    extracted(service, [])
    (root / "load.sql").write_text(repeated_quote_lines("-- revision two"), encoding="utf-8")
    service.add_sources(etl(), root, ["*.sql"], now() + timedelta(hours=1))
    extracted(service, [])
    extracted(service, [])

    planned = service.plan_reviews()
    review = claimed(service, TaskKind.review, verifier())

    assert (planned.new_tasks, planned.unknown_units) == (1, 0)
    assert (review.unit.revision, review.unit.first_line) == (
        document_revision(repeated_quote_lines("-- revision two")),
        1,
    )


def test_tasks_of_an_older_revision_end_when_the_document_changes(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a claimed extract task of a source file.
    Act: change the file and add it again, submit findings under the old task, then restore the first text and add
    it again.
    Assert: the old task is superseded and its submission is refused; progress counts it apart from failed tasks;
    the next task is on the new revision; the restored text makes the superseded task pending again.
    """
    service = declared_atlas(tmp_path / "atlas", atlas_databases)
    (tmp_path / "etl").mkdir()
    (tmp_path / "etl/load.sql").write_text(load_sql("select id"), encoding="utf-8")
    service.add_sources(etl(), tmp_path / "etl", ["*.sql"], now())
    old = claimed(service, TaskKind.extract, extractor())

    line_two_changed(service, tmp_path)
    late = service.submit_findings(old.lease, [], now())
    counts = service.progress().tasks.counts
    current = claimed(service, TaskKind.extract, extractor())
    (tmp_path / "etl/load.sql").write_text(load_sql("select id"), encoding="utf-8")
    restored = service.add_sources(etl(), tmp_path / "etl", ["*.sql"], now() + timedelta(hours=2))

    assert late == WrongTask(old.lease, SupersededTask(old.id, TaskKind.extract, old.unit))
    assert TaskCount(TaskKind.extract, TaskState.superseded, 1) in counts
    assert not any(count.state is TaskState.failed for count in counts)
    assert current.unit.revision == document_revision(load_sql("select customer_id"))
    assert restored == SourcesAdded(files=1, not_text=0, unreadable=0, gone=0)
    assert claimed(service, TaskKind.extract, extractor()).id == old.id


def test_judgments_are_recorded_after_a_reading_from_another_clone(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a review of the second revision of a source file that waits for judgments of the three claims that
    the revision kept. Then another session adds a reading of a third revision without their quotes.
    Act: submit a judgment for each listed claim.
    Assert: the verdicts are recorded, since the claims to judge are read by the ids that the task lists.
    """
    service, claims = sourced_atlas(tmp_path, atlas_databases)
    line_two_changed(service, tmp_path)
    extracted(service, [])
    service.plan_reviews()
    review = claimed(service, TaskKind.review, verifier())
    service.submit_findings(review.lease, [], now())
    with service.writer.begin() as connection:
        add_documents(connection, [code_text("codebase:etl/load.sql", "-- another text\n", "codebase:etl")])
        add_records(
            connection,
            build_test_project().id,
            readings=[
                Reading(
                    readers=read_by_extractor(),
                    document="codebase:etl/load.sql",
                    revision=document_revision("-- another text\n"),
                    producer=Script(kind="script", name="add-sources"),
                    recorded=now() + timedelta(hours=2),
                )
            ],
        )

    result = service.submit_judgments(
        review.lease,
        judgments_of(
            [
                {"outcome": "upheld", "claim": claim.id, "method": "stated"}
                for claim in (claims.rule, claims.scope, claims.customer)
            ]
        ),
        now(),
    )

    assert result == JudgmentsRecorded(verdicts=3)


def test_new_rule_with_the_expression_of_a_rule_held_on_the_target_is_refused(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: a rule live whose only scope holds on the view active_customer, and a claimed extract task on the
    view's SQL.
    Act: submit a new rule with the same expression, required on the table customer, and the derivation of the
    view from the table.
    Assert: the new rule is refused with a problem that names the rule live, its scope because only the refused
    rule declares it, and the derivation is accepted.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    declare(
        service,
        {"kind": "rule", "ref": rule("live"), "description": "Only live rows.", "expression": "deleted_at is null"},
        rule_scope("live", dataset("shop", "crm", "active_customer"), "holds"),
    )
    task = claimed(service, TaskKind.extract, extractor())
    new_rule: Payload = {
        "kind": "rule",
        "ref": rule("soft-delete"),
        "description": "where deleted_at is null",
        "expression": "deleted_at IS NULL",
    }

    result = service.submit_findings(
        task.lease,
        [
            finding(new_rule, 3, "where deleted_at is null"),
            finding(rule_scope("soft-delete", dataset("shop", "crm", "customer"), "required"), 3, "deleted_at"),
            finding(view_id_from_table(), 1, "select id"),
        ],
        now(),
    )

    assert result == FindingsRefused(
        accepted=1,
        problems=(
            "findings.0: rule:soft-delete has the expression of rule:live, which is in scope on "
            "dataset:shop/crm/active_customer: use rule:live instead of declaring a new rule",
            "findings.1: rule:soft-delete is declared only by the refused findings.0",
        ),
        attempts_left=1,
        held=0,
    )


def test_kept_claim_is_judged_only_in_the_unit_it_belongs_to(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a source file of two units with a claim on line 5, whose quote line 50 repeats. Line 1 changes, so the
    new revision keeps the claim, and the second new unit gets a claim of its own.
    Act: plan reviews, and submit no findings in the review of each unit.
    Assert: the kept claim is judged in the first unit only, and the second unit judges only its own claim.
    """
    service = declared_atlas(tmp_path / "atlas", atlas_databases)
    root = tmp_path / "etl"
    root.mkdir()
    (root / "load.sql").write_text(repeated_quote_lines("-- revision one"), encoding="utf-8")
    service.add_sources(etl(), root, ["*.sql"], now())
    extracted(service, [finding(soft_delete_rule(), 5, "where deleted_at is null")])
    extracted(service, [])
    (root / "load.sql").write_text(repeated_quote_lines("-- revision two"), encoding="utf-8")
    service.add_sources(etl(), root, ["*.sql"], now() + timedelta(hours=1))
    extracted(service, [])
    extracted(service, [finding(customer_declaration(), 45, "line 45")])
    kept, own = claims_by(service, "atlas-extractor")

    service.plan_reviews()
    judged: dict[int, set[str]] = {}
    for _ in range(2):
        review = claimed(service, TaskKind.review, verifier())
        match service.submit_findings(review.lease, [], now()):
            case Reviewed(comparison=comparison):
                judged[review.unit.first_line] = {claim.id for claim in comparison.to_judge}
            case other:
                pytest.fail(f"expected a review, got {other}")

    assert judged == {1: {kept.id}, 41: {own.id}}


def test_map_lists_what_agents_extract(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: an atlas that imported the shop catalog.
    Act: read the documents that wait for a plan, then plan them and read again.
    Assert: only the view's SQL waits, about the view, and nothing waits after the plan.
    """
    service = imported_atlas(tmp_path, atlas_databases)

    before = service.unplanned()
    plan_all(service)
    after = service.unplanned()

    assert [(found.document, found.about, len(found.lines)) for found in before] == [
        (definition_document(), "dataset:shop/crm/active_customer", 3)
    ]
    assert after == []


def five_line_sources(tmp_path: Path, databases: Atlases) -> AtlasService:
    """An atlas with codebase:etl/load.sql, whose line 3 is blank."""
    service = declared_atlas(tmp_path / "atlas", databases)
    root = tmp_path / "etl"
    root.mkdir()
    (root / "load.sql").write_text("insert into t\nselect 1\n\nfrom s\nwhere x\n")
    service.add_sources(etl(), root, ["*.sql"], now())
    return service


def test_plan_needs_each_non_blank_line_once(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a five-line source whose line 3 is blank.
    Act: plan with a slice past the end, overlapping slices, a missed line, an unknown document and a twice-used
    batch name, then plan slices that skip only the blank line.
    Assert: the first plan is refused with each problem, and the second plans two tasks in one batch.
    """
    service = five_line_sources(tmp_path, atlas_databases)
    load = "codebase:etl/load.sql"

    bad = service.plan(
        [
            Batch(name="etl", slices=(Slice(document=load, first_line=1, last_line=2),)),
            Batch(
                name="etl",
                slices=(
                    Slice(document=load, first_line=2, last_line=2),
                    Slice(document=load, first_line=5, last_line=6),
                    Slice(document="codebase:etl/gone.sql", first_line=1, last_line=1),
                ),
            ),
        ]
    )
    good = service.plan(
        [
            Batch(
                name="etl",
                slices=(
                    Slice(document=load, first_line=1, last_line=2),
                    Slice(document=load, first_line=4, last_line=5),
                ),
            )
        ]
    )

    assert bad == Refused(
        (
            "batch etl is named twice",
            f"{load} lines 5-6 are not in 1-5",
            f"{load} lines 1-2 and 2-2 overlap",
            f"{load} lines 4 are in no slice",
            "codebase:etl/gone.sql is not waiting for a plan: call atlas_map",
        )
    )
    assert good == Planned(tasks=2, batches=1)


def test_open_batch_name_is_refused(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a planned source whose batch has open tasks, and a new source.
    Act: plan the new source in a batch of the same name.
    Assert: the plan is refused.
    """
    service = five_line_sources(tmp_path, atlas_databases)
    service.plan([Batch(name="etl", slices=(Slice(document="codebase:etl/load.sql", first_line=1, last_line=5),))])
    (tmp_path / "etl" / "more.sql").write_text("select 2\n")
    service.add_sources(etl(), tmp_path / "etl", ["*.sql"], now())

    result = service.plan(
        [Batch(name="etl", slices=(Slice(document="codebase:etl/more.sql", first_line=1, last_line=1),))]
    )

    assert result == Refused(("batch etl has open tasks",))


def stored_problems(service: AtlasService, task: ClaimedTask) -> list[str] | None:
    with service.writer.connect() as connection:
        return connection.scalar(select(orm.Task.problems).where(orm.Task.id == task.id))


def bad_quote() -> Finding:
    return finding(view_filter(), 3, "where removed_at is null")


def test_good_findings_enter_the_atlas_beside_a_bad_one(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a claimed extract task on the view's SQL, and two attempts per task.
    Act: submit a good finding and one whose quote is not in its line, then the corrected finding with the good
    one repeated.
    Assert: the good finding is a claim at once and the refusal costs one attempt; the second submission adds only
    the corrected claim, counts the repeated one as held, and completes the task.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = claimed(service, TaskKind.extract, extractor())
    good = finding(view_id_from_table(), 1, "select id")

    first = service.submit_findings(task.lease, [good, bad_quote()], now())
    after_first = claims_by(service, "atlas-extractor")
    second = service.submit_findings(task.lease, [good, finding(view_filter(), 3, "where deleted_at is null")], now())

    assert first == FindingsRefused(
        accepted=1,
        problems=("findings.1: the quote is not in lines 3-3: 'where removed_at is null'",),
        attempts_left=1,
        held=0,
    )
    assert [claim.statement for claim in after_first] == [parse(view_id_from_table())]
    assert second == Extracted(claims=1, held=1)
    assert len(claims_by(service, "atlas-extractor")) == 2
    assert TaskCount(TaskKind.extract, TaskState.done, 1) in service.progress().tasks.counts


def test_task_with_accepted_findings_is_done_when_the_attempts_run_out(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: a claimed extract task, and two attempts per task.
    Act: submit a good finding beside a bad one, then the bad one again.
    Assert: the task is done, the bad finding is dropped, and the task's problems count it.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = claimed(service, TaskKind.extract, extractor())

    service.submit_findings(task.lease, [finding(view_id_from_table(), 1, "select id"), bad_quote()], now())
    last = service.submit_findings(task.lease, [bad_quote()], now())

    assert last == Extracted(claims=0, held=0, dropped=1)
    assert stored_problems(service, task) == [
        "1 findings were dropped when the attempts ran out",
        "findings.0: the quote is not in lines 3-3: 'where removed_at is null'",
    ]
    assert len(claims_by(service, "atlas-extractor")) == 1
    assert service.progress().tasks.failed == ()


def test_findings_that_parse_are_accepted_beside_one_that_does_not(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: a claimed extract task, a problem of a finding that did not parse, and a good finding that parsed.
    Act: refuse the submission.
    Assert: the good finding becomes a claim, and the refusal lists the other's problem and costs one attempt.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = claimed(service, TaskKind.extract, extractor())
    unparsed = "findings.0.statement: Input tag 'copy' does not match any of the expected tags"

    result = service.refuse(task.lease, (unparsed,), {1: finding(view_id_from_table(), 1, "select id")}, 1, now())

    assert result == FindingsRefused(accepted=1, problems=(unparsed,), attempts_left=1, held=0)
    assert [claim.statement for claim in claims_by(service, "atlas-extractor")] == [parse(view_id_from_table())]


def test_review_compares_once_every_finding_is_accepted(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: an extraction of the view's SQL with two claims, and a claimed review.
    Act: the verifier reproduces one claim beside a bad finding, then submits the corrected finding alone.
    Assert: the first submission records no verdict and no claim, and counts the reproduced claim as held; the
    second upholds both claims, the first one from the earlier submission.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    extracted(
        service, [finding(view_id_from_table(), 1, "select id"), finding(view_filter(), 3, "where deleted_at is null")]
    )
    service.plan_reviews()
    review = claimed(service, TaskKind.review, verifier())

    first = service.submit_findings(review.lease, [finding(view_id_from_table(), 1, "select id"), bad_quote()], now())
    verdicts_before = verdicts_by(service, "atlas-verifier")
    second = service.submit_findings(review.lease, [finding(view_filter(), 3, "where deleted_at is null")], now())

    assert first == FindingsRefused(
        accepted=1,
        problems=("findings.1: the quote is not in lines 3-3: 'where removed_at is null'",),
        attempts_left=1,
        held=1,
    )
    assert verdicts_before == []
    assert not claims_by(service, "atlas-verifier")
    match second:
        case Reviewed(comparison=comparison, dropped=0):
            assert len(comparison.upheld) == 2
            assert comparison.to_judge == ()
        case other:
            pytest.fail(f"expected a review, got {other}")
    assert TaskCount(TaskKind.review, TaskState.done, 1) in service.progress().tasks.counts


def test_review_compares_when_the_attempts_run_out(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: an extraction of the view's SQL with two claims, a claimed review, and two attempts per task.
    Act: the verifier reproduces one claim beside a bad finding twice.
    Assert: the second submission compares: it upholds the reproduced claim, lists the other for judgment, and
    counts the dropped finding.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    extracted(
        service, [finding(view_id_from_table(), 1, "select id"), finding(view_filter(), 3, "where deleted_at is null")]
    )
    service.plan_reviews()
    review = claimed(service, TaskKind.review, verifier())

    service.submit_findings(review.lease, [finding(view_id_from_table(), 1, "select id"), bad_quote()], now())
    last = service.submit_findings(review.lease, [bad_quote()], now())

    match last:
        case Reviewed(comparison=comparison, dropped=1):
            assert len(comparison.upheld) == 1
            assert [claim.statement for claim in comparison.to_judge] == [parse(view_filter())]
        case other:
            pytest.fail(f"expected a review with a dropped finding, got {other}")


class GatedSearch(FakeThingSearch):
    """Counts rebuilds. A rebuild waits at `clear` until the gate opens."""

    def __init__(self) -> None:
        super().__init__()
        self.gate = asyncio.Event()
        self.clears = 0

    async def clear(self) -> None:
        self.clears += 1
        await self.gate.wait()
        await super().clear()


def test_index_waits_while_tasks_are_open_and_rebuilds_once_when_the_last_ends(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: an atlas with two planned extract tasks, and a search index.
    Act: complete the first task and follow; then complete the second task and follow.
    Assert: the first follow pauses the index and changes no entry; the second starts one rebuild and returns
    before the rebuild ends, which then brings the index to the database's stamp.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    (root := tmp_path / "etl").mkdir()
    (root / "load.sql").write_text("select 1\n", encoding="utf-8")
    service.add_sources(etl(), root, ["*.sql"], now())
    plan_all(service)
    search = GatedSearch()
    batches = [batch.batch for batch in service.progress().tasks.batches]

    def complete(batch: str) -> AtlasService:
        worker = AtlasService(service.writer, service_settings(), service.project, ReaderVersions())
        assignment = worker.claim_task(TaskKind.extract, batch, extractor(), now())
        if assignment is None:
            pytest.fail(f"no task in batch {batch}")
        worker.submit_findings(assignment.task.lease, [], now())
        return worker

    async def run() -> tuple[str | None, str | None, int, bool]:
        index = ThingIndex(search, atlas_databases.open(tmp_path).reader, timedelta(seconds=5))
        await asyncio.to_thread(follow, index, complete(batches[0]))
        paused = search.stamp if not search.entries else None
        await asyncio.to_thread(follow, index, complete(batches[1]))
        waiting = search.stamp
        search.gate.set()
        await asyncio.gather(*index.running)
        with atlas_databases.open(tmp_path).reader.begin() as connection:
            current = search.stamp == read_database_stamp(connection).text
        return paused, waiting, search.clears, current

    paused, waiting, clears, current = asyncio.run(run())

    assert len(batches) == 2
    assert paused == build_paused_stamp()
    assert waiting == build_paused_stamp()
    assert clears == 1
    assert current
    assert "concept:customer" in search.entries


def assigned(service: AtlasService, batch: str) -> Assignment:
    assignment = service.claim_task(TaskKind.extract, batch, extractor(), now())
    if assignment is None:
        pytest.fail(f"no extract task to claim in {batch}")
    return assignment


def test_untrack_deletes_unfinished_tasks_and_track_plans_their_lines_again(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: a tracked repo whose five-line source is planned in two slices, one done and one claimed.
    Act: untrack the repo, track it again, plan over a done line, plan the waiting lines, submit under the old
    lease and claim the new task.
    Assert: untrack deletes the claimed task and keeps the done one, nothing waits while untracked, the claimed
    slice's lines wait after the track, a plan over a done line is refused, the old lease names no task, and the
    new lease has a new id.
    """
    service = declared_atlas(tmp_path / "atlas", atlas_databases)
    root = tmp_path / "etl"
    root.mkdir()
    (root / "load.sql").write_text("insert into t\nselect 1\n\nfrom s\nwhere x\n")
    load = "codebase:etl/load.sql"
    service.track_repo(root, None, ["*.sql"], None, now())
    match service.select_tracked(None):
        case Refused(problems=problems):
            pytest.fail(f"expected the tracked items, got {problems}")
        case items:
            service.read_tracked(items, now())
    service.plan(
        [
            Batch(
                name="etl",
                slices=(
                    Slice(document=load, first_line=1, last_line=2),
                    Slice(document=load, first_line=4, last_line=5),
                ),
            )
        ]
    )
    service.submit_findings(assigned(service, "etl").task.lease, [], now())
    held = assigned(service, "etl").task

    untracked = service.untrack("codebase:etl", now())
    counts = service.progress().tasks.counts
    while_untracked = service.unplanned()
    service.track_repo(root, None, None, None, now())
    waiting = [(found.document, found.waiting) for found in service.unplanned()]
    over_done = service.plan([Batch(name="again", slices=(Slice(document=load, first_line=1, last_line=5),))])
    replanned = service.plan([Batch(name="again", slices=(Slice(document=load, first_line=4, last_line=5),))])
    late = service.submit_findings(held.lease, [], now())
    fresh = assigned(service, "again").task

    assert untracked == Untracked(deleted_tasks=1)
    assert counts == (TaskCount(TaskKind.extract, TaskState.done, 1),)
    assert while_untracked == []
    assert waiting == [(load, (4, 5))]
    assert over_done == Refused((f"{load} lines 1-2 are planned already",))
    assert replanned == Planned(tasks=1, batches=1)
    assert late == WrongTask(held.lease, None)
    assert fresh.lease > held.lease


def test_reset_deletes_tasks_worker_claims_and_summaries_and_keeps_declarations(
    tmp_path: Path, atlas_databases: Atlases
) -> None:
    """
    Arrange: a tracked repo whose source file has extracted claims reviewed by a verifier, and a stored file
    summary.
    Act: reset the build.
    Assert: the tasks, worker claims, the namespace that the atlas stated for them, worker verdicts and summaries
    are gone; the system, codebase and concept stay declared; the file waits for a plan again and plans again.
    """
    service, _ = sourced_atlas(tmp_path, atlas_databases)
    service.plan_reviews()
    review = claimed(service, TaskKind.review, verifier())
    service.submit_findings(review.lease, load_findings(), now())
    service.track_repo(tmp_path / "etl", "etl", ["*.sql"], None, now())
    service.record_summaries("codebase:etl", {"load.sql": "Loads customers."}, now())

    result = service.reset_build()

    assert result == BuildReset(tasks=2, claims=5, verdicts=4, summaries=1)
    assert claims_by(service, "atlas-extractor") == []
    assert verdicts_by(service, "atlas-verifier") == []
    with service.writer.connect() as connection:
        assert connection.scalar(select(orm.Task.id)) is None
        assert connection.scalar(select(orm.FileSummary.path)) is None
        things = set(connection.scalars(select(orm.Thing.key)))
    assert {"system:shop", "codebase:etl", "concept:customer"} <= things
    assert "field:shop/crm/customer/id" not in things
    assert "namespace:shop/crm" not in things
    assert [found.document for found in service.unplanned()] == ["codebase:etl/load.sql"]
    match service.plan(batches_of(service.unplanned(), max_lines=40)):
        case Planned(tasks=count):
            assert count == 1
        case other:
            pytest.fail(f"expected a plan, got {other}")


def test_reset_of_an_untracked_project_deletes_nothing(tmp_path: Path, atlas_databases: Atlases) -> None:
    """
    Arrange: an atlas that tracks nothing, with declarations only.
    Act: reset the build.
    Assert: every count is zero and the declarations stay.
    """
    service = declared_atlas(tmp_path / "atlas", atlas_databases)
    with service.writer.connect() as connection:
        before = set(connection.scalars(select(orm.Thing.key)))

    result = service.reset_build()

    assert result == BuildReset(tasks=0, claims=0, verdicts=0, summaries=0)
    with service.writer.connect() as connection:
        assert set(connection.scalars(select(orm.Thing.key))) == before
