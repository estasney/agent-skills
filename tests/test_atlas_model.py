from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

import pytest
from pydantic import TypeAdapter, ValidationError

from agent_skills_mcp.atlas import evidence
from agent_skills_mcp.atlas.claims import (
    AgentProducer,
    Claim,
    Disputed,
    PersonProducer,
    Superseded,
    Tier,
    Verdict,
    VerificationMethod,
    Verified,
)
from agent_skills_mcp.atlas.evidence import CodeCitation, NoteSource
from agent_skills_mcp.atlas.files import AtlasFiles
from agent_skills_mcp.atlas.physical import ColumnAddress, RelationAddress, id_from_first_address
from agent_skills_mcp.atlas.statements import (
    ColumnLineageStatement,
    LineageInput,
    Statement,
    Transformation,
)


@pytest.fixture
def at() -> datetime:
    return datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


@pytest.fixture
def column_ids() -> tuple[str, str]:
    """Ids of a source column and a renamed copy of it in another system."""
    return (
        id_from_first_address(ColumnAddress(system="CRM", schema_name="sales", relation="customer", column="cust_nm")),
        id_from_first_address(
            ColumnAddress(system="DW", schema_name="core", relation="dim_customer", column="customer_name")
        ),
    )


@pytest.fixture
def rename(column_ids: tuple[str, str]) -> ColumnLineageStatement:
    source, output = column_ids
    return ColumnLineageStatement(
        output=output, inputs=(LineageInput(source=source, transformation=Transformation.identity),)
    )


@pytest.fixture
def code_evidence() -> CodeCitation:
    return CodeCitation(
        repository="etl",
        commit="a" * 40,
        path=PurePosixPath("load/customer.sql"),
        start_line=10,
        end_line=14,
        unit_hash="b" * 64,
    )


@pytest.fixture
def producer() -> AgentProducer:
    return AgentProducer(tier=Tier.small, model="haiku", task="lineage-etl-1")


def test_object_id_depends_on_kind_and_address() -> None:
    """
    Arrange: a relation address, the same address again, and a column address under it.
    Act: compute the first-sight id of each.
    Assert: equal addresses give equal ids, and the column's id differs from the relation's.
    """
    relation = RelationAddress(system="CRM", schema_name="sales", relation="customer")

    ids = [
        id_from_first_address(relation),
        id_from_first_address(RelationAddress(system="CRM", schema_name="sales", relation="customer")),
        id_from_first_address(ColumnAddress(system="CRM", schema_name="sales", relation="customer", column="id")),
    ]

    assert ids[0] == ids[1]
    assert ids[0] != ids[2]


def test_transformation_type_follows_from_subtype() -> None:
    """
    Arrange: every OpenLineage subtype.
    Act: read whether each one is direct.
    Assert: identity, transformation and aggregation are direct, and the rest are indirect.
    """
    direct = {transformation for transformation in Transformation if transformation.is_direct}

    assert direct == {Transformation.identity, Transformation.transformation, Transformation.aggregation}


def test_statement_parses_by_kind(rename: ColumnLineageStatement) -> None:
    """
    Arrange: a rename statement dumped to JSON.
    Act: parse the JSON as any statement.
    Assert: the result is the same column lineage statement.
    """
    parsed = TypeAdapter[Statement](Statement).validate_json(rename.model_dump_json())

    assert parsed == rename


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (
            {
                "kind": "join",
                "left": ["o-" + "1" * 16, "o-" + "2" * 16],
                "right": ["o-" + "3" * 16],
                "cardinality": "one_to_one",
            },
            "right has 1",
        ),
        ({"kind": "column_lineage", "output": "o-" + "1" * 16, "inputs": []}, "at least 1"),
        (
            {
                "kind": "query_convention",
                "convention": "soft_delete",
                "scope": {"kind": "relation", "relation": "o-" + "1" * 16, "columns": ["o-" + "2" * 16]},
                "predicate": "  ",
            },
            "at least 1",
        ),
        ({"kind": "system", "system": "CRM", "names": []}, "at least 1"),
    ],
    ids=["join-unpaired-columns", "lineage-without-inputs", "convention-blank-predicate", "system-without-names"],
)
def test_invalid_statements_are_rejected(payload: dict[str, object], message: str) -> None:
    """
    Arrange: a join with unpaired columns, lineage with no inputs, a convention with a blank predicate, and a system
    with no names.
    Act: parse each one as a statement.
    Assert: validation fails with the reason.
    """
    with pytest.raises(ValidationError, match=message):
        TypeAdapter[Statement](Statement).validate_python(payload)


def test_code_citation_rejects_reversed_lines(code_evidence: CodeCitation) -> None:
    """
    Arrange: a code citation.
    Act: copy it with the end line before the start line, through validation.
    Assert: validation fails.
    """
    with pytest.raises(ValidationError, match="before start_line"):
        CodeCitation.model_validate(code_evidence.model_dump() | {"start_line": 20})


def test_claim_id_follows_statement_and_evidence(
    rename: ColumnLineageStatement, code_evidence: CodeCitation, producer: AgentProducer, at: datetime
) -> None:
    """
    Arrange: one rename statement with code evidence, and the same statement with testimony.
    Act: record both claims.
    Assert: the ids differ, and a claim whose id does not match its content fails validation.
    """
    testimony = evidence.TestimonyCitation(
        source=NoteSource(path=PurePosixPath("notes/sync.md"), content_hash="c" * 64), quote="cust_nm is the name"
    )

    from_code = Claim.record(rename, code_evidence, producer, at)
    from_note = Claim.record(rename, testimony, PersonProducer(person="analyst"), at)

    assert from_code.id != from_note.id
    with pytest.raises(ValidationError, match="does not match"):
        Claim.model_validate(from_code.model_dump() | {"id": from_note.id})


def test_verdict_cannot_point_at_its_own_claim(
    rename: ColumnLineageStatement, code_evidence: CodeCitation, producer: AgentProducer, at: datetime
) -> None:
    """
    Arrange: a recorded claim.
    Act: build verdicts that dispute or supersede the claim with itself.
    Assert: both fail validation.
    """
    claim = Claim.record(rename, code_evidence, producer, at)

    with pytest.raises(ValidationError, match="dispute itself"):
        Verdict(claim=claim.id, decision=Disputed(against=(claim.id,)), producer=producer, decided_at=at)
    with pytest.raises(ValidationError, match="supersede itself"):
        Verdict(claim=claim.id, decision=Superseded(by=claim.id), producer=producer, decided_at=at)


def test_files_round_trip_per_task(
    tmp_path: Path, rename: ColumnLineageStatement, code_evidence: CodeCitation, producer: AgentProducer, at: datetime
) -> None:
    """
    Arrange: an empty atlas, a claim, and a verdict on it from a top-tier task.
    Act: append the claim twice from two tasks and the verdict once, then read everything back.
    Assert: each task wrote its own file, and the records read back equal the ones written.
    """
    files = AtlasFiles(tmp_path)
    claim = Claim.record(rename, code_evidence, producer, at)
    verifier = AgentProducer(tier=Tier.top, model="opus", task="verify-1")
    verdict = Verdict(
        claim=claim.id,
        decision=Verified(method=VerificationMethod.blind_reextraction),
        producer=verifier,
        decided_at=at,
    )

    files.append_claims("task-b", [claim])
    files.append_claims("task-a", [claim])
    files.append_verdicts("verify-1", [verdict])

    assert sorted(path.name for path in files.claims_dir.iterdir()) == ["task-a.jsonl", "task-b.jsonl"]
    assert files.read_claims() == [claim, claim]
    assert files.read_verdicts() == [verdict]


def test_invalid_line_names_its_file(tmp_path: Path) -> None:
    """
    Arrange: a claims file whose second line is not a claim.
    Act: read the claims.
    Assert: the error names the file and line.
    """
    files = AtlasFiles(tmp_path)
    files.claims_dir.mkdir()
    (files.claims_dir / "broken.jsonl").write_text("\n{}\n")

    with pytest.raises(ValueError, match=r"broken\.jsonl:2"):
        files.read_claims()
