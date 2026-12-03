import json
from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter

from agent_skills_mcp.atlas.claims import Agent, Passage
from agent_skills_mcp.atlas.submission import Accepted, Extraction, Refused, SourceUnit, parse_extraction
from tests.atlas_payloads import Payload, concept, dataset, field


def load_script() -> SourceUnit:
    return SourceUnit(
        document="dw/jobs/load_customers.sql",
        revision="3f2c1d9",
        first_line=1,
        lines=(
            "insert into sales.customers (customer_key, region)",
            "select customer_id,",
            "       substr(postal_code, 1, 2)",
            "from crm.public.customer",
            "where deleted_at is null",
        ),
    )


def declared() -> set[str]:
    return {
        "dataset:dw/sales/customers",
        "field:dw/sales/customers/customer_key",
        "field:dw/sales/customers/region",
        "dataset:crm/public/customer",
        "field:crm/public/customer/customer_id",
        "field:crm/public/customer/postal_code",
        "concept:customer",
    }


def region_finding() -> Payload:
    return {
        "statement": {
            "kind": "derivation",
            "target": field("dw", "sales", "customers", "region"),
            "source": field("crm", "public", "customer", "postal_code"),
            "transformation": "transformation",
            "expression": "substr(postal_code, 1, 2)",
        },
        "first_line": 3,
        "last_line": 3,
        "quote": "substr(postal_code, 1, 2)",
    }


def parse(returned: str) -> Accepted | Refused:
    return parse_extraction(
        returned,
        load_script(),
        declared(),
        Agent(kind="agent", name="extractor", model="small"),
        datetime(2026, 12, 1, tzinfo=UTC),
    )


def problems_of(result: Accepted | Refused) -> tuple[str, ...]:
    match result:
        case Refused(problems=problems):
            return problems
        case Accepted():
            return ()


def test_return_that_fits_becomes_claims_that_cite_the_unit() -> None:
    """
    Arrange: a unit of five lines, and a return with one derivation that quotes line 3.
    Act: parse the return.
    Assert: it is accepted as one claim, whose evidence is a passage of the unit at its revision.
    """
    result = parse(json.dumps({"findings": [region_finding()]}))

    match result:
        case Accepted(claims=(claim,)):
            assert claim.evidence == Passage(
                kind="passage",
                document="dw/jobs/load_customers.sql",
                revision="3f2c1d9",
                first_line=3,
                last_line=3,
                quote="substr(postal_code, 1, 2)",
            )
        case other:
            pytest.fail(f"expected one accepted claim, got {other}")


def test_quote_may_differ_from_the_lines_in_spacing_only() -> None:
    """
    Arrange: a return whose quote spans two lines and joins them with one space.
    Act: parse the return.
    Assert: it is accepted, because the cited lines hold the same words in the same order.
    """
    finding = {
        **region_finding(),
        "first_line": 2,
        "last_line": 3,
        "quote": "select customer_id, substr(postal_code, 1, 2)",
    }

    assert problems_of(parse(json.dumps({"findings": [finding]}))) == ()


@pytest.mark.parametrize(
    ("returned", "problem"),
    [
        pytest.param(
            "The job copies customers and removes deleted ones.", "Invalid JSON", id="prose in place of the model"
        ),
        pytest.param(
            json.dumps({"findings": [{**region_finding(), "note": "probably right"}]}),
            "findings.0.note: Extra inputs are not permitted",
            id="a field outside the model",
        ),
        pytest.param(
            json.dumps(
                {
                    "findings": [
                        {
                            **region_finding(),
                            "statement": {
                                "kind": "concept",
                                "ref": concept("client"),
                                "definition": "A customer of the company.",
                            },
                        }
                    ]
                }
            ),
            "findings.0.statement: Input tag 'concept' found using 'kind' does not match any of the expected tags",
            id="a concept declared by an extracting agent",
        ),
        pytest.param(
            json.dumps({"findings": [{**region_finding(), "quote": "left(postal_code, 2)"}]}),
            "findings.0: the quote is not in lines 3-3: 'left(postal_code, 2)'",
            id="a quote that the cited lines do not hold",
        ),
        pytest.param(
            json.dumps({"findings": [{**region_finding(), "first_line": 9, "last_line": 12}]}),
            "findings.0: lines 9-12 are outside the unit, which holds lines 1-5",
            id="lines outside the unit",
        ),
        pytest.param(
            json.dumps(
                {
                    "findings": [
                        {
                            "statement": {
                                "kind": "derivation",
                                "target": dataset("dw", "sales", "customers"),
                                "source": field("crm", "public", "customer", "deleted_at"),
                                "transformation": "filter",
                            },
                            "first_line": 5,
                            "last_line": 5,
                            "quote": "where deleted_at is null",
                        }
                    ]
                }
            ),
            "field:crm/public/customer/deleted_at is not declared",
            id="a field that the atlas has not declared",
        ),
    ],
)
def test_return_with_one_problem_is_refused_whole(returned: str, problem: str) -> None:
    """
    Arrange: a return that breaks the boundary in one way.
    Act: parse the return.
    Assert: it is refused and the problem says what to correct.
    """
    problems = problems_of(parse(returned))

    assert any(problem in found for found in problems), problems


def test_good_finding_beside_a_bad_one_does_not_enter_the_atlas() -> None:
    """
    Arrange: a return with one finding that fits and one whose quote is not in the cited lines.
    Act: parse the return.
    Assert: the return is refused, so the agent corrects it and no partial result is stored.
    """
    bad = {**region_finding(), "quote": "left(postal_code, 2)"}

    result = parse(json.dumps({"findings": [region_finding(), bad]}))

    assert problems_of(result) == ("findings.1: the quote is not in lines 3-3: 'left(postal_code, 2)'",)


def test_form_of_the_return_is_one_json_schema_without_the_controlled_declarations() -> None:
    """
    Arrange: the extraction type.
    Act: build its JSON schema, which the harness gives to the agent as the required form of its return.
    Assert: the schema offers no declaration of a system, a codebase or a concept.
    """
    schema = TypeAdapter(Extraction).json_schema()

    kinds = set(schema["$defs"]["ExtractedStatement"]["discriminator"]["mapping"])
    assert kinds.isdisjoint({"system", "codebase", "concept"})
    assert {"derivation", "access", "meaning", "rule_scope", "gap"} <= kinds
