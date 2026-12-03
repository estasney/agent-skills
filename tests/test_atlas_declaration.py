from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter, ValidationError

from agent_skills_mcp.atlas.claims import Person, Report
from agent_skills_mcp.atlas.declaration import ControlledStatement, accept_declarations
from agent_skills_mcp.atlas.submission import Accepted, Refused
from tests.atlas_payloads import Payload, concept, dataset, field, system


def statements(payloads: list[Payload]) -> tuple[ControlledStatement, ...]:
    return TypeAdapter(tuple[ControlledStatement, ...]).validate_python(payloads)


def declare(payloads: list[Payload], declared: set[str]) -> Accepted | Refused:
    return accept_declarations(
        statements(payloads),
        Report(kind="report", origin="data steward", content="The CRM holds customers in public.customer."),
        declared,
        Person(kind="person", name="steward"),
        datetime(2026, 12, 1, tzinfo=UTC),
    )


def test_system_with_its_dataset_and_field_is_accepted_in_one_submission() -> None:
    """
    Arrange: an empty atlas, and a system, a dataset of it and a field of the dataset in one submission.
    Act: accept the declarations.
    Assert: each becomes a claim whose evidence is the report.
    """
    result = declare(
        [
            {"kind": "system", "ref": system("crm")},
            {"kind": "dataset", "ref": dataset("crm", "public", "customer")},
            {"kind": "field", "ref": field("crm", "public", "customer", "customer_id"), "data_type": "bigint"},
        ],
        set(),
    )

    match result:
        case Accepted(claims=claims):
            assert [claim.statement.kind for claim in claims] == ["system", "dataset", "field"]
            assert all(claim.evidence.kind == "report" for claim in claims)
        case Refused(problems=problems):
            pytest.fail(f"expected accepted claims, got {problems}")


def test_concept_with_a_name_is_accepted() -> None:
    """
    Arrange: a concept and an acronym for it.
    Act: accept the declarations.
    Assert: both become claims.
    """
    result = declare(
        [
            {"kind": "concept", "ref": concept("customer"), "definition": "A party that buys from the company."},
            {"kind": "name", "subject": concept("customer"), "name": "CUST"},
        ],
        set(),
    )

    match result:
        case Accepted(claims=claims):
            assert len(claims) == 2
        case Refused(problems=problems):
            pytest.fail(f"expected accepted claims, got {problems}")


def test_thing_without_its_container_is_refused() -> None:
    """
    Arrange: a field whose dataset neither the atlas nor the submission declares.
    Act: accept the declarations.
    Assert: it is refused and the problem names the missing dataset.
    """
    result = declare(
        [{"kind": "field", "ref": field("crm", "public", "customer", "customer_id")}],
        {"system:crm"},
    )

    assert result == Refused(("dataset:crm/public/customer is not declared: add its declaration to the statements",))


def test_statement_that_needs_a_passage_is_not_a_controlled_statement() -> None:
    """
    Arrange: a derivation, which needs lines of a source as evidence.
    Act: parse it as a controlled statement.
    Assert: parsing fails, so a report cannot carry lineage.
    """
    derivation: Payload = {
        "kind": "derivation",
        "target": field("dw", "sales", "customers", "region"),
        "source": field("crm", "public", "customer", "postal_code"),
        "transformation": "transformation",
    }

    with pytest.raises(ValidationError, match="Input tag 'derivation' found using 'kind' does not match"):
        statements([derivation])
