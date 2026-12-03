import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import TypeAdapter

from agent_skills_mcp.atlas.claims import Agent, Claim, Reading, Rejected, Report, Script, Upheld, Verdict
from agent_skills_mcp.atlas.declaration import ControlledStatement
from agent_skills_mcp.atlas.index import State
from agent_skills_mcp.atlas.ledger import ClaimedTask, FailedTask, TaskCount, TaskKind, TaskState
from agent_skills_mcp.atlas.refs import CodebaseRef, SystemRef
from agent_skills_mcp.atlas.review import Judgment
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
)
from agent_skills_mcp.atlas.submission import Accepted, Finding, Refused
from agent_skills_mcp.settings import AtlasSettings
from tests.atlas_payloads import Payload, concept, dataset, field, parse, system


def now() -> datetime:
    return datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


def open_service(atlas: Path) -> AtlasService:
    return AtlasService(atlas, AtlasSettings(unit_lines=40, lease=timedelta(minutes=10), max_attempts=2))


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


def declared_atlas(atlas: Path) -> AtlasService:
    """An atlas that declares the system shop, the codebase etl and the concept customer."""
    service = open_service(atlas)
    declare(
        service,
        {"kind": "system", "ref": system("shop")},
        {"kind": "codebase", "ref": {"kind": "codebase", "codebase": "etl"}},
        {"kind": "concept", "ref": concept("customer"), "definition": "A person who buys."},
    )
    return service


def shop_rows() -> str:
    """A table with two columns and a view with its SQL and one column."""
    rows: list[Payload] = [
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
    return "\n".join(json.dumps(row) for row in rows) + "\n"


def imported_atlas(atlas: Path) -> AtlasService:
    service = declared_atlas(atlas)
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
    return [adapter.validate_json(line) for line in path.read_text(encoding="utf-8").splitlines()]


def definition_document() -> str:
    return "catalog/shop/definitions/dataset/crm/active_customer.sql"


def test_import_keeps_the_rows_and_definitions_and_plans_their_extraction(tmp_path: Path) -> None:
    """
    Arrange: an atlas that declares the system shop.
    Act: import a rows file with a table and a view, then claim an extract task.
    Assert: the atlas keeps the rows file and the view's SQL as files, a script claims each row, one reading covers
    the rows file, and the only extract task is on the view's SQL.
    """
    service = declared_atlas(tmp_path)

    result = service.import_catalog(shop_rows(), now())
    task = claimed(service, TaskKind.extract, extractor())

    assert result == CatalogImported(claims=6, definitions=1, new_tasks=1)
    assert (tmp_path / "catalog/shop/rows.jsonl").read_text(encoding="utf-8") == shop_rows()
    assert (tmp_path / definition_document()).read_text(encoding="utf-8") == (
        "select id\nfrom crm.customer\nwhere deleted_at is null\n"
    )
    claims = records(tmp_path / "claims/catalog-shop.jsonl", TypeAdapter(Claim))
    assert len(claims) == 6
    assert all(claim.producer == Script(kind="script", name="catalog-import") for claim in claims)
    (reading,) = records(tmp_path / "readings/catalog-shop.jsonl", TypeAdapter(Reading))
    assert (reading.document, reading.first_line, reading.last_line) == ("catalog/shop/rows.jsonl", 1, 5)
    assert task.unit.document == definition_document()
    assert task.unit.lines == ("select id", "from crm.customer", "where deleted_at is null")


def test_second_import_of_the_same_file_adds_nothing(tmp_path: Path) -> None:
    """
    Arrange: an atlas that imported the shop catalog.
    Act: import the same file again.
    Assert: no claim, reading or task is added.
    """
    service = imported_atlas(tmp_path)

    again = service.import_catalog(shop_rows(), now() + timedelta(days=1))

    assert again == CatalogImported(claims=0, definitions=1, new_tasks=0)
    assert len((tmp_path / "claims/catalog-shop.jsonl").read_text(encoding="utf-8").splitlines()) == 6
    assert len((tmp_path / "readings/catalog-shop.jsonl").read_text(encoding="utf-8").splitlines()) == 1


def test_import_for_an_undeclared_system_is_refused(tmp_path: Path) -> None:
    """
    Arrange: an empty atlas.
    Act: import the shop catalog.
    Assert: the import is refused because shop is not declared, and nothing is written.
    """
    service = open_service(tmp_path)

    result = service.import_catalog(shop_rows(), now())

    assert result == Refused(("system:shop is not declared",))
    assert not (tmp_path / "claims").exists()
    assert not (tmp_path / "catalog").exists()


def test_sources_skip_files_that_are_not_text_or_outside_the_root(tmp_path: Path) -> None:
    """
    Arrange: a codebase directory with a text file, a binary file and a link to a file outside it.
    Act: add its SQL files as sources, then claim the extract task.
    Assert: only the text file becomes a task, its document is the codebase key and its path, and the binary file
    is counted.
    """
    service = declared_atlas(tmp_path / "atlas")
    root = tmp_path / "etl"
    (root / "jobs").mkdir(parents=True)
    (root / "jobs/load.sql").write_text("select id\nfrom crm.customer\n", encoding="utf-8")
    (root / "jobs/blob.sql").write_bytes(b"\x00\x01")
    (tmp_path / "secret.sql").write_text("select 1\n", encoding="utf-8")
    (root / "jobs/link.sql").symlink_to(tmp_path / "secret.sql")

    result = service.add_sources(etl(), root, ["**/*.sql"])
    task = claimed(service, TaskKind.extract, extractor())

    assert result == SourcesAdded(files=1, not_text=1, new_tasks=1)
    assert task.unit.document == "codebase:etl/jobs/load.sql"


def test_sources_of_an_undeclared_home_are_refused(tmp_path: Path) -> None:
    """
    Arrange: an empty atlas and a directory with one file.
    Act: add the file as a source of the codebase etl.
    Assert: the call is refused because etl is not declared.
    """
    (tmp_path / "load.sql").write_text("select 1\n", encoding="utf-8")

    result = open_service(tmp_path / "atlas").add_sources(etl(), tmp_path, ["*.sql"])

    assert result == Refused(("codebase:etl is not declared",))


def test_refused_extractions_use_up_the_attempts(tmp_path: Path) -> None:
    """
    Arrange: a claimed extract task on the view's SQL, and two attempts per task.
    Act: submit a finding whose quote is not in its line, twice.
    Assert: the first refusal leaves one attempt, the second fails the task, progress lists its problems, and no
    claim of the extractor is written.
    """
    service = imported_atlas(tmp_path)
    task = claimed(service, TaskKind.extract, extractor())
    wrong = [finding(view_id_from_table(), 1, "select name")]

    first = service.submit_findings(task.id, wrong, now())
    second = service.submit_findings(task.id, wrong, now())
    progress = service.progress()

    problem = "findings.0: the quote is not in lines 1-1: 'select name'"
    assert first == Refusal(problems=(problem,), attempts_left=1)
    assert second == Refusal(problems=(problem,), attempts_left=0)
    assert progress.tasks.failed == (FailedTask(task.id, TaskKind.extract, task.unit, (problem,)),)
    assert not (tmp_path / "claims/atlas-extractor.jsonl").exists()


def test_unparsed_submission_costs_an_attempt(tmp_path: Path) -> None:
    """
    Arrange: a claimed extract task.
    Act: refuse a submission that did not parse.
    Assert: the task keeps one attempt.
    """
    service = imported_atlas(tmp_path)
    task = claimed(service, TaskKind.extract, extractor())

    result = service.refuse(task.id, ("findings: Input should be a valid list",))

    assert result == Refusal(problems=("findings: Input should be a valid list",), attempts_left=1)


def test_accepted_extraction_writes_claims_and_a_reading(tmp_path: Path) -> None:
    """
    Arrange: a claimed extract task on the view's SQL.
    Act: submit one finding.
    Assert: the claim cites the definition file, a reading covers the unit, and the task is done.
    """
    service = imported_atlas(tmp_path)
    task = claimed(service, TaskKind.extract, extractor())

    result = service.submit_findings(task.id, [finding(view_id_from_table(), 1, "select id")], now())

    assert result == Extracted(claims=1)
    (claim,) = records(tmp_path / "claims/atlas-extractor.jsonl", TypeAdapter(Claim))
    assert claim.statement == parse(view_id_from_table())
    assert claim.producer == extractor()
    (reading,) = records(tmp_path / "readings/atlas-extractor.jsonl", TypeAdapter(Reading))
    assert (reading.document, reading.first_line, reading.last_line) == (definition_document(), 1, 3)
    assert TaskCount(TaskKind.extract, TaskState.done, 1) in service.progress().tasks.counts


def test_empty_extraction_completes_the_task(tmp_path: Path) -> None:
    """
    Arrange: a claimed extract task.
    Act: submit no findings.
    Assert: the task is done and a reading is written.
    """
    service = imported_atlas(tmp_path)
    task = claimed(service, TaskKind.extract, extractor())

    result = service.submit_findings(task.id, [], now())

    assert result == Extracted(claims=0)
    assert len(records(tmp_path / "readings/atlas-extractor.jsonl", TypeAdapter(Reading))) == 1


def test_review_upholds_what_it_reproduces_and_judges_the_rest(tmp_path: Path) -> None:
    """
    Arrange: an extraction of the view's SQL with two claims, and a planned review.
    Act: the verifier reproduces one claim and finds a new name, then rejects the claim it did not reproduce.
    Assert: the reproduced claim is upheld, the name is a new claim of the verifier, the other claim is listed
    for judgment and then rejected, and progress counts the verdicts.
    """
    service = imported_atlas(tmp_path)
    extract = claimed(service, TaskKind.extract, extractor())
    service.submit_findings(
        extract.id,
        [finding(view_id_from_table(), 1, "select id"), finding(view_filter(), 3, "where deleted_at is null")],
        now(),
    )
    extracted = {
        claim.statement: claim for claim in records(tmp_path / "claims/atlas-extractor.jsonl", TypeAdapter(Claim))
    }
    filter_claim = extracted[parse(view_filter())]
    name: Payload = {"kind": "name", "subject": dataset("shop", "crm", "customer"), "name": "crm.customer"}

    planned = service.plan_reviews()
    review = claimed(service, TaskKind.review, verifier())
    reviewed = service.submit_findings(
        review.id, [finding(view_id_from_table(), 1, "select id"), finding(name, 2, "crm.customer")], now()
    )
    judgments = TypeAdapter(list[Judgment]).validate_python(
        [{"outcome": "rejected", "claim": filter_claim.id, "reason": "wrong_detail"}]
    )
    judged = service.submit_judgments(review.id, judgments, now())
    progress = service.progress()

    assert planned.new_tasks == 1
    match reviewed:
        case Reviewed(comparison=comparison):
            assert [verdict.claim for verdict in comparison.upheld] == [extracted[parse(view_id_from_table())].id]
            assert [claim.statement for claim in comparison.new_claims] == [parse(name)]
            assert comparison.to_judge == (filter_claim,)
        case other:
            pytest.fail(f"expected a review, got {other}")
    assert judged == JudgmentsRecorded(verdicts=1)
    verdicts = records(tmp_path / "verdicts/atlas-verifier.jsonl", TypeAdapter[Upheld | Rejected](Verdict))
    assert [(verdict.outcome, verdict.claim) for verdict in verdicts] == [
        ("upheld", extracted[parse(view_id_from_table())].id),
        ("rejected", filter_claim.id),
    ]
    assert progress.claims[State.upheld] == 1
    assert progress.claims[State.rejected] == 1
    assert TaskCount(TaskKind.review, TaskState.done, 1) in progress.tasks.counts


def test_judgments_that_miss_a_listed_claim_are_refused(tmp_path: Path) -> None:
    """
    Arrange: a review task that waits for the judgment of one claim.
    Act: submit no judgment.
    Assert: the submission is refused and names the claim.
    """
    service = imported_atlas(tmp_path)
    extract = claimed(service, TaskKind.extract, extractor())
    service.submit_findings(extract.id, [finding(view_filter(), 3, "where deleted_at is null")], now())
    service.plan_reviews()
    review = claimed(service, TaskKind.review, verifier())
    service.submit_findings(review.id, [], now())
    (claim,) = records(tmp_path / "claims/atlas-extractor.jsonl", TypeAdapter(Claim))

    result = service.submit_judgments(review.id, [], now())

    assert result == Refusal(problems=(f"{claim.id} has no judgment",), attempts_left=1)


def test_submission_to_a_task_in_another_stage_is_refused(tmp_path: Path) -> None:
    """
    Arrange: a claimed extract task.
    Act: submit judgments for it, and findings for a task that does not exist.
    Assert: both name the task and its stage, and cost no attempt.
    """
    service = imported_atlas(tmp_path)
    task = claimed(service, TaskKind.extract, extractor())

    judgments = service.submit_judgments(task.id, [], now())
    unknown = service.submit_findings(type(task.id)(99), [], now())

    assert judgments == WrongTask(task.id, task)
    assert unknown == WrongTask(type(task.id)(99), None)


def test_datasets_are_rendered_with_their_fields(tmp_path: Path) -> None:
    """
    Arrange: an atlas that imported the shop catalog and finished the extraction of the view's SQL.
    Act: add the datasets of shop, then claim the next extract task.
    Assert: each dataset is one task, whose document is the dataset key and whose lines name its fields.
    """
    service = imported_atlas(tmp_path)
    service.submit_findings(claimed(service, TaskKind.extract, extractor()).id, [], now())

    result = service.add_datasets(shop())
    assignment = service.claim_task(TaskKind.extract, extractor(), now())

    assert result == DatasetsAdded(datasets=2, new_tasks=2)
    match assignment:
        case Assignment(task=task, declared=declared):
            assert task.unit.document == "dataset:shop/crm/active_customer"
            assert task.unit.lines == ("dataset:shop/crm/active_customer", "field:shop/crm/active_customer/id")
            assert declared == ("codebase:etl", "concept:customer", "system:shop")
        case None:
            pytest.fail("no dataset task to claim")
