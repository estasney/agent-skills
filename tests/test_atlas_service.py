import json
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import TypeAdapter
from sqlalchemy import select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.base import WriterName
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
from agent_skills_mcp.atlas.db import AtlasDatabases
from agent_skills_mcp.atlas.declaration import ControlledStatement
from agent_skills_mcp.atlas.files import AtlasFiles
from agent_skills_mcp.atlas.index import rules_in_force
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
from agent_skills_mcp.atlas.refs import CodebaseRef, SystemRef
from agent_skills_mcp.atlas.review import Judged, Judgment
from agent_skills_mcp.atlas.service import (
    Assignment,
    AtlasService,
    CatalogImported,
    DatasetsAdded,
    Extracted,
    JudgmentsRecorded,
    Refusal,
    Reviewed,
    SourcesAdded,
    WrongTask,
    synced_index,
)
from agent_skills_mcp.atlas.statements import RuleStatus
from agent_skills_mcp.atlas.submission import Finding
from agent_skills_mcp.atlas.units import document_revision, numbered_lines
from agent_skills_mcp.settings import AtlasSettings
from tests.atlas_payloads import Payload, concept, dataset, field, parse, rule, rule_scope, system


def now() -> datetime:
    return datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


def service_settings() -> AtlasSettings:
    return AtlasSettings(unit_lines=40, lease=timedelta(minutes=10), max_attempts=2)


def open_service(atlas: Path, databases: AtlasDatabases) -> AtlasService:
    """The atlas directory must exist, as the tools require."""
    atlas.mkdir(parents=True, exist_ok=True)
    return AtlasService(atlas, databases.open(atlas), service_settings())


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
    match service.declare(parsed, Report(kind="report", origin="the user", content="We run shop."), person(), now()):
        case Accepted():
            pass
        case Refused(problems=problems):
            pytest.fail(f"expected the declarations to be accepted, got {problems}")


def declared_atlas(atlas: Path, databases: AtlasDatabases) -> AtlasService:
    """An atlas that declares the system shop, the codebase etl and the concept customer."""
    service = open_service(atlas, databases)
    declare(
        service,
        {"kind": "system", "ref": system("shop")},
        {"kind": "codebase", "ref": {"kind": "codebase", "codebase": "etl"}},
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


def imported_atlas(atlas: Path, databases: AtlasDatabases) -> AtlasService:
    service = declared_atlas(atlas, databases)
    match service.import_catalog(shop_rows(), now()):
        case CatalogImported():
            return service
        case Refused(problems=problems):
            pytest.fail(f"expected an import, got {problems}")


def claimed(service: AtlasService, kind: TaskKind, worker: Agent) -> ClaimedTask:
    assignment = service.claim_task(kind, worker, now())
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


def records[R](path: Path, adapter: TypeAdapter[R]) -> list[R]:
    return [adapter.validate_json(line) for line in numbered_lines(path.read_text(encoding="utf-8"))]


def customer_declaration() -> Payload:
    return {"kind": "dataset", "ref": dataset("shop", "crm", "customer")}


def extracted(service: AtlasService, findings: list[Finding]) -> None:
    task = claimed(service, TaskKind.extract, extractor())
    match service.submit_findings(task.lease, findings, now()):
        case Extracted():
            pass
        case other:
            pytest.fail(f"expected an extraction, got {other}")


def definition_document() -> str:
    return "catalog/shop/definitions/dataset/crm/active_customer.sql"


def test_import_keeps_the_rows_and_definitions_and_plans_their_extraction(
    tmp_path: Path, atlas_databases: AtlasDatabases
) -> None:
    """
    Arrange: an atlas that declares the system shop.
    Act: import a rows file with a table and a view, then claim an extract task.
    Assert: the atlas keeps the rows file and the view's SQL as files, a script claims each row, a script reads
    the rows file and the definition, and the only extract task is on the view's SQL and is about the view.
    """
    service = declared_atlas(tmp_path, atlas_databases)

    result = service.import_catalog(shop_rows(), now())
    task = claimed(service, TaskKind.extract, extractor())

    assert result == CatalogImported(claims=6, definitions=1, gone=0, new_tasks=1)
    assert (tmp_path / "catalog/shop/rows.jsonl").read_text(encoding="utf-8") == shop_rows()
    assert (tmp_path / definition_document()).read_text(encoding="utf-8") == (
        "select id\nfrom crm.customer\nwhere deleted_at is null\n"
    )
    claims = records(tmp_path / "claims/catalog-shop.jsonl", TypeAdapter(Claim))
    assert len(claims) == 6
    assert all(claim.producer == Script(kind="script", name="catalog-import") for claim in claims)
    readings = records(tmp_path / "readings/catalog-shop.jsonl", TypeAdapter(Reading))
    assert [(reading.document, reading.revision) for reading in readings] == [
        ("catalog/shop/rows.jsonl", document_revision(shop_rows())),
        (definition_document(), task.unit.revision),
    ]
    assert all(reading.producer == Script(kind="script", name="catalog-import") for reading in readings)
    assert (task.unit.document, task.about) == (definition_document(), "dataset:shop/crm/active_customer")
    assert task.unit.lines == ("select id", "from crm.customer", "where deleted_at is null")


def test_second_import_of_the_same_file_adds_nothing(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
    """
    Arrange: an atlas that imported the shop catalog.
    Act: import the same file again.
    Assert: no claim, reading or task is added.
    """
    service = imported_atlas(tmp_path, atlas_databases)

    again = service.import_catalog(shop_rows(), now() + timedelta(days=1))

    assert again == CatalogImported(claims=0, definitions=1, gone=0, new_tasks=0)
    assert len(records(tmp_path / "claims/catalog-shop.jsonl", TypeAdapter(Claim))) == 6
    assert len(records(tmp_path / "readings/catalog-shop.jsonl", TypeAdapter(Reading))) == 2


def test_catalog_imported_as_a_then_b_then_a(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
    """
    Arrange: an atlas that imported catalog A, with a view, and holds an extractor's claim on the view's SQL.
    Act: import catalog B, which lacks the view, then import A again.
    Assert: B keeps the claims of the rows it still has and adds no claim; the view's declaration and the claim
    on the view's SQL are stale after B; after A again no claim is stale, and no task or claim is added.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    extracted(service, [finding(view_id_from_table(), 1, "select id")])
    catalog_b = rows_text(shop_row_payloads()[:3])
    catalog_claims = records(tmp_path / "claims/catalog-shop.jsonl", TypeAdapter(Claim))
    view = next(claim for claim in catalog_claims if claim.statement == parse(view_declaration()))
    on_view_sql = only_claim(tmp_path / "claims/atlas-extractor.jsonl")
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

    assert to_b == CatalogImported(claims=0, definitions=0, gone=1, new_tasks=0)
    assert (after_b[view.id], after_b[on_view_sql.id]) == (State.stale, State.stale)
    assert {after_b[claim.id] for claim in on_customer} == {State.unverified}
    assert not definition_after_b
    assert back_to_a == CatalogImported(claims=0, definitions=1, gone=0, new_tasks=0)
    assert State.stale not in after_a.values()
    assert len(records(tmp_path / "claims/catalog-shop.jsonl", TypeAdapter(Claim))) == 6


def test_catalog_without_one_column_makes_only_the_claims_of_that_column_stale(
    tmp_path: Path, atlas_databases: AtlasDatabases
) -> None:
    """
    Arrange: an atlas that imported the shop catalog.
    Act: import the catalog again without the column deleted_at.
    Assert: only the declaration of deleted_at is stale, the rows file gets a reading that keeps the other
    claims, and no claim is added.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    without_column = rows_text([row for row in shop_row_payloads() if row.get("field") != "deleted_at"])
    catalog_claims = records(tmp_path / "claims/catalog-shop.jsonl", TypeAdapter(Claim))

    result = service.import_catalog(without_column, now() + timedelta(days=1))
    states = claim_states(service)

    assert result == CatalogImported(claims=0, definitions=1, gone=0, new_tasks=0)
    assert [claim.statement for claim in catalog_claims if states[claim.id] is State.stale] == [
        parse({"kind": "field", "ref": field("shop", "crm", "customer", "deleted_at")})
    ]
    reading = records(tmp_path / "readings/catalog-shop.jsonl", TypeAdapter(Reading))[-1]
    assert (reading.document, len(reading.kept)) == ("catalog/shop/rows.jsonl", 5)


def test_import_for_an_undeclared_system_is_refused(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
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


def test_sources_skip_files_that_are_not_text_or_outside_the_root(
    tmp_path: Path, atlas_databases: AtlasDatabases
) -> None:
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

    assert result == SourcesAdded(files=1, not_text=1, gone=0, new_tasks=1)
    assert (task.unit.document, task.about) == ("codebase:etl/jobs/load.sql", "codebase:etl")
    (reading,) = records(tmp_path / "atlas/readings/add-sources.jsonl", TypeAdapter(Reading))
    assert (reading.document, reading.revision, reading.producer) == (
        "codebase:etl/jobs/load.sql",
        task.unit.revision,
        Script(kind="script", name="add-sources"),
    )


def test_deleted_file_goes_stale_only_for_a_call_with_its_pattern(
    tmp_path: Path, atlas_databases: AtlasDatabases
) -> None:
    """
    Arrange: a SQL file and a note, both added in one call and each with an extracted claim, then the SQL file
    deleted.
    Act: add the notes alone, then the SQL files alone.
    Assert: the call for the notes leaves the SQL file's claim as it was; the call for the SQL files counts the
    file as gone, reads it at the revision of the empty text, and its claim is stale.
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

    notes = service.add_sources(etl(), root, ["*.md"], now() + timedelta(hours=1))
    after_notes = service.progress().claims[State.stale]
    sql = service.add_sources(etl(), root, ["*.sql"], now() + timedelta(hours=2))
    after_sql = service.progress().claims[State.stale]

    assert notes == SourcesAdded(files=1, not_text=0, gone=0, new_tasks=0)
    assert sql == SourcesAdded(files=0, not_text=0, gone=1, new_tasks=0)
    assert (after_notes, after_sql) == (0, 1)
    readings = records(tmp_path / "atlas/readings/add-sources.jsonl", TypeAdapter(Reading))
    assert (readings[-1].document, readings[-1].revision) == ("codebase:etl/load.sql", document_revision(""))


def test_sources_of_an_undeclared_home_are_refused(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
    """
    Arrange: an empty atlas and a directory with one file.
    Act: add the file as a source of the codebase etl.
    Assert: the call is refused because etl is not declared.
    """
    (tmp_path / "load.sql").write_text("select 1\n", encoding="utf-8")

    result = open_service(tmp_path / "atlas", atlas_databases).add_sources(etl(), tmp_path, ["*.sql"], now())

    assert result == Refused(("codebase:etl is not declared",))


def test_refused_extractions_use_up_the_attempts(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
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
    assert first == Refusal(problems=(problem,), attempts_left=1)
    assert second == Refusal(problems=(problem,), attempts_left=0)
    assert progress.tasks.failed == (FailedTask(task.id, TaskKind.extract, task.unit, (problem,)),)
    assert not (tmp_path / "claims/atlas-extractor.jsonl").exists()


def test_unparsed_submission_costs_an_attempt(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
    """
    Arrange: a claimed extract task.
    Act: refuse a submission that did not parse.
    Assert: the task keeps one attempt.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = claimed(service, TaskKind.extract, extractor())

    result = service.refuse(task.lease, ("findings: Input should be a valid list",), {})

    assert result == Refusal(problems=("findings: Input should be a valid list",), attempts_left=1)


def test_accepted_extraction_writes_claims_and_no_reading(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
    """
    Arrange: a claimed extract task on the view's SQL.
    Act: submit one finding.
    Assert: the claim cites the definition file, the worker writes no reading, and the task is done.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = claimed(service, TaskKind.extract, extractor())

    result = service.submit_findings(task.lease, [finding(view_id_from_table(), 1, "select id")], now())

    assert result == Extracted(claims=1)
    (claim,) = records(tmp_path / "claims/atlas-extractor.jsonl", TypeAdapter(Claim))
    assert claim.statement == parse(view_id_from_table())
    assert claim.producer == extractor()
    assert not (tmp_path / "readings/atlas-extractor.jsonl").exists()
    assert TaskCount(TaskKind.extract, TaskState.done, 1) in service.progress().tasks.counts


def test_empty_extraction_completes_the_task(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
    """
    Arrange: a claimed extract task.
    Act: submit no findings.
    Assert: the task is done and no claim file of the worker is written.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    task = claimed(service, TaskKind.extract, extractor())

    result = service.submit_findings(task.lease, [], now())

    assert result == Extracted(claims=0)
    assert TaskCount(TaskKind.extract, TaskState.done, 1) in service.progress().tasks.counts
    assert not (tmp_path / "claims/atlas-extractor.jsonl").exists()


def test_submission_after_the_lease_ended_and_another_worker_claimed_is_refused(
    tmp_path: Path, atlas_databases: AtlasDatabases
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
    second = service.claim_task(TaskKind.extract, other, later)
    if second is None:
        pytest.fail("worker B got no task")

    late = service.submit_findings(first.lease, [finding(view_id_from_table(), 1, "select id")], later)
    current = service.submit_findings(second.task.lease, [], later)

    assert late == EndedLease(first.lease, first.id)
    assert not (tmp_path / "claims/atlas-extractor.jsonl").exists()
    assert current == Extracted(claims=0)


def test_derivation_from_a_table_with_a_required_rule_needs_a_rule_scope(
    tmp_path: Path, atlas_databases: AtlasDatabases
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
    with synced_index(atlas_databases.open(tmp_path), tmp_path) as index:
        in_force = rules_in_force(index, "dataset:shop/crm/active_customer")

    assert refused == Refusal(
        problems=(
            "findings.0: rule:soft-delete [deleted_at is null] is required on dataset:shop/crm/customer, and "
            "dataset:shop/crm/active_customer derives from it: add a rule_scope of this rule on "
            "dataset:shop/crm/active_customer, with status holds if the process applies the rule and required if "
            "it does not",
        ),
        attempts_left=1,
    )
    assert accepted == Extracted(claims=2)
    assert [(rule_in_force.rule, rule_in_force.status) for rule_in_force in in_force] == [
        ("rule:soft-delete", RuleStatus.holds)
    ]


def test_review_upholds_what_it_reproduces_and_judges_the_rest(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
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
    by_statement = {
        claim.statement: claim for claim in records(tmp_path / "claims/atlas-extractor.jsonl", TypeAdapter(Claim))
    }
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
    verdicts = records(tmp_path / "verdicts/atlas-verifier.jsonl", TypeAdapter[Upheld | Rejected](Verdict))
    assert [(verdict.outcome, verdict.claim) for verdict in verdicts] == [
        ("upheld", by_statement[parse(view_id_from_table())].id),
        ("rejected", filter_claim.id),
    ]
    assert (progress.claims[State.upheld], progress.claims[State.rejected]) == (1, 1)
    assert TaskCount(TaskKind.review, TaskState.done, 1) in progress.tasks.counts
    assert again.new_tasks == 0


def test_a_person_decides_a_claim_that_a_verifier_rejected(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
    """
    Arrange: an extractor's claim that a verifier rejected.
    Act: a person records an upheld verdict on it, and a verdict on a claim id that the atlas does not hold.
    Assert: the claim is upheld by the person's verdict, written with a person producer; the unknown id is
    refused.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    extracted(service, [finding(view_filter(), 3, "where deleted_at is null")])
    (claim,) = records(tmp_path / "claims/atlas-extractor.jsonl", TypeAdapter(Claim))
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
    assert len(records(tmp_path / "verdicts/jane-doe.jsonl", TypeAdapter[Upheld | Rejected](Verdict))) == 1


def test_judgments_that_miss_a_listed_claim_are_refused(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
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
    (claim,) = records(tmp_path / "claims/atlas-extractor.jsonl", TypeAdapter(Claim))

    result = service.submit_judgments(review.lease, [], now())

    assert result == Refusal(problems=(f"{claim.id} has no judgment",), attempts_left=1)


def test_submission_to_a_task_in_another_stage_is_refused(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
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


def test_datasets_are_rendered_with_their_fields(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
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
    assignment = service.claim_task(TaskKind.extract, extractor(), now())

    assert result == DatasetsAdded(datasets=2, gone=0, new_tasks=2)
    match assignment:
        case Assignment(task=task, declared=declared, datasets=datasets, left_out=left_out):
            assert (task.unit.document, task.about) == ("dataset:shop/crm/active_customer",) * 2
            assert task.unit.lines == ("dataset:shop/crm/active_customer", "field:shop/crm/active_customer/id")
            assert declared == ("system:shop", "codebase:etl", "concept:customer")
            assert datasets == ()
            assert left_out == 0
        case None:
            pytest.fail("no dataset task to claim")


def test_the_list_of_declared_things_is_bounded(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
    """
    Arrange: the shop catalog imported into an atlas that lists at most two keys per task.
    Act: claim the extract task on the view's SQL.
    Assert: two keys are listed and the result counts the keys left out.
    """
    imported_atlas(tmp_path, atlas_databases)
    service = AtlasService(
        tmp_path, atlas_databases.open(tmp_path), service_settings().model_copy(update={"listed_keys": 2})
    )

    assignment = service.claim_task(TaskKind.extract, extractor(), now())

    match assignment:
        case Assignment(declared=declared, datasets=datasets, left_out=left_out):
            assert len(declared) + sum(1 + len(dataset.fields) for dataset in datasets) == 2
            assert left_out > 0
        case None:
            pytest.fail("no task to claim")


def view_declaration() -> Payload:
    return {"kind": "dataset", "ref": dataset("shop", "crm", "active_customer")}


def only_claim(path: Path) -> Claim:
    (claim,) = records(path, TypeAdapter(Claim))
    return claim


def claim_states(service: AtlasService) -> dict[str, State]:
    """The state of each claim that the index holds, by id."""
    with synced_index(service.database, service.atlas_dir) as index:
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


def sourced_atlas(tmp_path: Path, databases: AtlasDatabases) -> tuple[AtlasService, LoadClaims]:
    """An atlas with the source file etl/load.sql, extracted into one claim per finding of `load_findings`."""
    service = declared_atlas(tmp_path / "atlas", databases)
    (tmp_path / "etl").mkdir()
    (tmp_path / "etl/load.sql").write_text(load_sql("select id"), encoding="utf-8")
    service.add_sources(etl(), tmp_path / "etl", ["*.sql"], now())
    extracted(service, load_findings())
    rule_claim, scope, id_claim, customer = records(tmp_path / "atlas/claims/atlas-extractor.jsonl", TypeAdapter(Claim))
    return service, LoadClaims(rule=rule_claim, scope=scope, id=id_claim, customer=customer)


def line_two_changed(service: AtlasService, tmp_path: Path) -> SourcesAdded | Refused:
    """Line 2 of load.sql no longer holds the quote "select id". Lines 1 and 3 stay as they were."""
    (tmp_path / "etl/load.sql").write_text(load_sql("select customer_id"), encoding="utf-8")
    return service.add_sources(etl(), tmp_path / "etl", ["*.sql"], now() + timedelta(hours=1))


def statement_rows(service: AtlasService) -> tuple[list[tuple[str, str]], list[str]]:
    """The declared things with the claim of each, and the claims of the rule scopes."""
    with synced_index(service.database, service.atlas_dir) as index:
        things = [
            (key, claim) for key, claim in index.execute(select(orm.Thing.key, orm.Thing.claim).order_by(orm.Thing.key))
        ]
        scopes = list(index.scalars(select(orm.RuleScope.claim)))
    return things, scopes


def judgments_of(payloads: list[Payload]) -> list[Judgment]:
    return TypeAdapter(list[Judgment]).validate_python(payloads)


def test_changed_line_makes_only_its_claim_stale(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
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

    assert again == SourcesAdded(files=1, not_text=0, gone=0, new_tasks=1)
    assert states[claims.id.id] is State.stale
    assert {states[claim.id] for claim in (claims.rule, claims.scope, claims.customer)} == {State.upheld}
    assert len(records(tmp_path / "atlas/verdicts/atlas-verifier.jsonl", TypeAdapter[Upheld | Rejected](Verdict))) == 4
    assert things_after == [thing for thing in things_before if thing[0] != "field:shop/crm/customer/id"]
    assert scopes_after == scopes_before == [claims.scope.id]
    reading = records(tmp_path / "atlas/readings/add-sources.jsonl", TypeAdapter(Reading))[-1]
    assert set(reading.kept) == {claims.rule.id, claims.scope.id, claims.customer.id}
    counted = service.progress().claims
    assert (counted[State.upheld], counted[State.stale]) == (3, 1)


def test_required_rule_stays_in_force_after_an_unrelated_edit(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
    """
    Arrange: a source file whose first line states a rule that is required on the table customer.
    Act: change line 2 of the file and add it again.
    Assert: the rule is still required on customer.
    """
    service, _ = sourced_atlas(tmp_path, atlas_databases)

    line_two_changed(service, tmp_path)
    with synced_index(service.database, service.atlas_dir) as index:
        in_force = rules_in_force(index, "dataset:shop/crm/customer")

    assert [(rule.rule, rule.status) for rule in in_force] == [("rule:soft-delete", RuleStatus.required)]


def test_person_upheld_verdict_survives_an_unrelated_edit(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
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


def test_rejected_claim_stays_rejected_when_its_file_changes_or_goes(
    tmp_path: Path, atlas_databases: AtlasDatabases
) -> None:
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
    assert gone == SourcesAdded(files=0, not_text=0, gone=1, new_tasks=0)
    assert after_delete[claims.id.id] is State.rejected
    assert {after_delete[claim.id] for claim in (claims.rule, claims.scope, claims.customer)} == {State.stale}


def test_second_extraction_of_a_changed_file_adds_no_copy_of_a_kept_claim(
    tmp_path: Path, atlas_databases: AtlasDatabases
) -> None:
    """
    Arrange: a source file with claims, whose line 2 changed and which was added again.
    Act: extract the new revision with the statements of the kept claims and one new statement.
    Assert: only the new statement becomes a claim.
    """
    service, _ = sourced_atlas(tmp_path, atlas_databases)
    line_two_changed(service, tmp_path)
    customer_id: Payload = {"kind": "field", "ref": field("shop", "crm", "customer", "customer_id")}
    task = claimed(service, TaskKind.extract, extractor())

    result = service.submit_findings(
        task.lease, [*load_findings()[:2], finding(customer_id, 2, "customer_id"), load_findings()[3]], now()
    )

    assert result == Extracted(claims=1)
    written = records(tmp_path / "atlas/claims/atlas-extractor.jsonl", TypeAdapter(Claim))
    assert [claim.statement for claim in written[4:]] == [parse(customer_id)]


def test_review_after_a_refresh_upholds_a_kept_claim(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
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


def test_verifier_does_not_uphold_its_own_claim_in_a_second_lease(
    tmp_path: Path, atlas_databases: AtlasDatabases
) -> None:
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

    second = service.claim_task(TaskKind.review, verifier(), later)
    if second is None:
        pytest.fail("the verifier got no task")
    reviewed = service.submit_findings(second.task.lease, findings, later)

    own = only_claim(tmp_path / "atlas/claims/atlas-verifier.jsonl")
    assert second.task.id == first.id
    match reviewed:
        case Reviewed(comparison=comparison):
            assert (comparison.upheld, comparison.new_claims) == ((), ())
            assert {claim.id for claim in comparison.to_judge} == {claims.rule.id, claims.scope.id, claims.id.id}
        case other:
            pytest.fail(f"expected a review, got {other}")
    verdicts = records(tmp_path / "atlas/verdicts/atlas-verifier.jsonl", TypeAdapter[Upheld | Rejected](Verdict))
    assert [verdict.claim for verdict in verdicts] == [claims.customer.id]
    assert claim_states(service)[own.id] is State.unverified


def test_new_rendering_keeps_the_meaning_of_an_unchanged_field(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
    """
    Arrange: the rendering of the table customer, with a meaning claim on the line of the field id.
    Act: a person describes the field deleted_at, and the datasets are added again.
    Assert: the rendering is a new revision, and the meaning claim stays unverified.
    """
    service = imported_atlas(tmp_path, atlas_databases)
    extracted(service, [])
    service.add_datasets(shop(), now())
    extracted(service, [])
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
    claim = only_claim(tmp_path / "claims/atlas-extractor.jsonl")
    declare(
        service,
        {"kind": "description", "subject": field("shop", "crm", "customer", "deleted_at"), "text": "When it left."},
    )

    again = service.add_datasets(shop(), now() + timedelta(hours=1))

    assert again == DatasetsAdded(datasets=2, gone=0, new_tasks=1)
    assert claim_states(service)[claim.id] is State.unverified


def test_full_rebuild_gives_the_states_of_the_incremental_loads(
    tmp_path: Path, atlas_databases: AtlasDatabases
) -> None:
    """
    Arrange: a source file with claims, one rejected and one upheld by a person, changed on line 2 and added
    again, and extracted again.
    Act: copy the record files into a new atlas directory, whose index is built from them in one load.
    Assert: each claim has the state that the incremental loads gave it.
    """
    service, claims = sourced_atlas(tmp_path, atlas_databases)
    service.record_verdicts(
        judgments_of(
            [
                {"outcome": "rejected", "claim": claims.rule.id, "reason": "not_stated"},
                {"outcome": "upheld", "claim": claims.scope.id, "method": "stated"},
            ]
        ),
        Person(kind="person", name="jane-doe"),
        now(),
    )
    line_two_changed(service, tmp_path)
    extracted(service, [finding(customer_declaration(), 3, "crm.customer")])
    incremental = claim_states(service)
    for folder in ("claims", "verdicts", "readings"):
        shutil.copytree(tmp_path / "atlas" / folder, tmp_path / "copy" / folder)

    rebuilt = claim_states(open_service(tmp_path / "copy", atlas_databases))

    assert rebuilt == incremental
    assert (incremental[claims.rule.id], incremental[claims.scope.id], incremental[claims.id.id]) == (
        State.rejected,
        State.upheld,
        State.stale,
    )


def test_file_task_lists_only_the_concepts_that_its_text_names(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
    """
    Arrange: a codebase with one file that names no concept and one that names the concept customer.
    Act: claim the extract task of each file.
    Assert: both list the system and the codebase, and only the second lists the concept.
    """
    service = declared_atlas(tmp_path / "atlas", atlas_databases)
    root = tmp_path / "etl"
    root.mkdir()
    (root / "a.sql").write_text("delete from staging.batch\n", encoding="utf-8")
    (root / "b.sql").write_text("-- one row per customer\nselect 1\n", encoding="utf-8")
    service.add_sources(etl(), root, ["*.sql"], now())

    listed = [service.claim_task(TaskKind.extract, extractor(), now()) for _ in range(2)]

    assert [(assignment.task.unit.document, assignment.declared) for assignment in listed if assignment] == [
        ("codebase:etl/a.sql", ("codebase:etl", "system:shop")),
        ("codebase:etl/b.sql", ("concept:customer", "codebase:etl", "system:shop")),
    ]


def test_refusal_of_a_partly_parsed_submission_checks_the_findings_that_parse(
    tmp_path: Path, atlas_databases: AtlasDatabases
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

    result = service.refuse(task.lease, (unparsed,), {1: finding(view_id_from_table(), 1, "select name")})

    assert result == Refusal(
        problems=(unparsed, "findings.1: the quote is not in lines 1-1: 'select name'"), attempts_left=1
    )


def test_dropped_column_whose_name_another_table_has_goes_stale(
    tmp_path: Path, atlas_databases: AtlasDatabases
) -> None:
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
    catalog_claims = records(tmp_path / "claims/catalog-shop.jsonl", TypeAdapter(Claim))

    service.import_catalog(without_column, now() + timedelta(days=1))
    states = claim_states(service)

    assert [
        states[claim.id]
        for statement in (view_id, table_id)
        for claim in catalog_claims
        if claim.statement == statement
    ] == [State.stale, State.unverified]


def test_claims_of_a_restored_file_come_back(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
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


def test_returning_revision_keeps_one_claim_per_statement(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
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
    second = records(tmp_path / "atlas/claims/atlas-extractor.jsonl", TypeAdapter(Claim))[-1]

    (tmp_path / "etl/load.sql").write_text(load_sql("select id"), encoding="utf-8")
    service.add_sources(etl(), tmp_path / "etl", ["*.sql"], now() + timedelta(hours=2))
    states = claim_states(service)
    things, _ = statement_rows(service)

    assert second.statement == claims.id.statement
    assert (states[claims.id.id], states[second.id]) == (State.unverified, State.stale)
    assert ("field:shop/crm/customer/id", claims.id.id) in things


def test_rejected_claim_is_not_kept_and_its_statement_is_not_claimed_again(
    tmp_path: Path, atlas_databases: AtlasDatabases
) -> None:
    """
    Arrange: a source file whose claim on line 3, the declaration of customer, a person rejected.
    Act: change line 2 and add the file again, then extract the new revision with the rejected statement on the
    unchanged line 3.
    Assert: the new reading does not keep the rejected claim, which stays rejected; the extraction adds no claim,
    because the rejected claim's quote is still in the unit.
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

    reading = records(tmp_path / "atlas/readings/add-sources.jsonl", TypeAdapter(Reading))[-1]
    assert set(reading.kept) == {claims.rule.id, claims.scope.id}
    assert claim_states(service)[claims.customer.id] is State.rejected
    assert result == Extracted(claims=0)


def repeated_quote_lines(first: str) -> str:
    """Sixty lines, two units of forty and twenty lines, with the same text on line 5 and on line 50."""
    lines = [first, *(f"line {number}" for number in range(2, 61))]
    lines[4] = lines[49] = "where deleted_at is null"
    return "\n".join(lines) + "\n"


def test_kept_claim_whose_quote_occurs_in_two_units_is_reviewed_once(
    tmp_path: Path, atlas_databases: AtlasDatabases
) -> None:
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


def test_tasks_of_an_older_revision_end_when_the_document_changes(
    tmp_path: Path, atlas_databases: AtlasDatabases
) -> None:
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
    assert restored == SourcesAdded(files=1, not_text=0, gone=0, new_tasks=1)
    assert claimed(service, TaskKind.extract, extractor()).id == old.id


def test_judgments_are_recorded_after_a_reading_from_another_clone(
    tmp_path: Path, atlas_databases: AtlasDatabases
) -> None:
    """
    Arrange: a review of the second revision of a source file that waits for judgments of the three claims that
    the revision kept. Then a reading of a third revision without their quotes arrives in the record files, as a
    pull from another clone of the atlas brings it.
    Act: submit a judgment for each listed claim.
    Assert: the verdicts are recorded, since the claims to judge are read by the ids that the task lists.
    """
    service, claims = sourced_atlas(tmp_path, atlas_databases)
    line_two_changed(service, tmp_path)
    extracted(service, [])
    service.plan_reviews()
    review = claimed(service, TaskKind.review, verifier())
    service.submit_findings(review.lease, [], now())
    AtlasFiles(tmp_path / "atlas").readings.append(
        WriterName("add-sources"),
        [
            Reading(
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
    tmp_path: Path, atlas_databases: AtlasDatabases
) -> None:
    """
    Arrange: a rule live whose only scope holds on the view active_customer, and a claimed extract task on the
    view's SQL.
    Act: submit a new rule with the same expression, required on the table customer, and the derivation of the
    view from the table.
    Assert: the submission is refused, and the problem names the rule live.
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

    assert result == Refusal(
        problems=(
            "findings.0: rule:soft-delete has the expression of rule:live, which is in scope on "
            "dataset:shop/crm/active_customer: use rule:live instead of declaring a new rule",
        ),
        attempts_left=1,
    )


def test_kept_claim_is_judged_only_in_the_unit_it_belongs_to(tmp_path: Path, atlas_databases: AtlasDatabases) -> None:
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
    kept, own = records(tmp_path / "atlas/claims/atlas-extractor.jsonl", TypeAdapter(Claim))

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
