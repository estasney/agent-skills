import json
from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter

from agent_skills_mcp.atlas.claims import Agent, Passage
from agent_skills_mcp.atlas.statements import RuleScope
from agent_skills_mcp.atlas.submission import (
    Accepted,
    Extraction,
    Grounding,
    Refused,
    RequiredRule,
    SourceUnit,
    parse_extraction,
)
from tests.atlas_payloads import Payload, concept, dataset, field, process, rule_scope, system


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
        "rule:exclude-deleted",
        "system:dw",
        "process:system:dw/jobs/load_customers",
    }


def soft_delete(held_scopes: tuple[RuleScope, ...] = ()) -> Grounding:
    """The atlas requires the rule exclude-deleted on the source table crm/public/customer."""
    return Grounding(
        declared=declared(),
        required_rules={"dataset:crm/public/customer": (RequiredRule("rule:exclude-deleted", "deleted_at is null"),)},
        held_scopes=held_scopes,
    )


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


def submit(returned: str, grounding: Grounding | None = None) -> Accepted | Refused:
    """Without a grounding, the atlas declares the things of `declared` and requires no rule."""
    return parse_extraction(
        returned,
        load_script(),
        Grounding(declared=declared(), required_rules={}, held_scopes=()) if grounding is None else grounding,
        Agent(kind="agent", name="extractor", model="small"),
        datetime(2026, 12, 1, tzinfo=UTC),
    )


def return_of(*findings: Payload) -> str:
    return json.dumps({"findings": list(findings)})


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
    result = submit(json.dumps({"findings": [region_finding()]}))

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

    assert problems_of(submit(json.dumps({"findings": [finding]}))) == ()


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
    problems = problems_of(submit(returned))

    assert any(problem in found for found in problems), problems


def test_good_finding_beside_a_bad_one_does_not_enter_the_atlas() -> None:
    """
    Arrange: a return with one finding that fits and one whose quote is not in the cited lines.
    Act: parse the return.
    Assert: the return is refused, so the agent corrects it and no partial result is stored.
    """
    bad = {**region_finding(), "quote": "left(postal_code, 2)"}

    result = submit(json.dumps({"findings": [region_finding(), bad]}))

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


def scope_finding(status: str) -> Payload:
    return {
        "statement": rule_scope("exclude-deleted", dataset("dw", "sales", "customers"), status),
        "first_line": 5,
        "last_line": 5,
        "quote": "where deleted_at is null",
    }


def table_finding() -> Payload:
    return {
        "statement": {
            "kind": "derivation",
            "target": dataset("dw", "sales", "customers"),
            "source": dataset("crm", "public", "customer"),
            "transformation": "transformation",
        },
        "first_line": 1,
        "last_line": 4,
        "quote": "insert into sales.customers",
    }


def missing_scope(position: int) -> str:
    return (
        f"findings.{position}: rule:exclude-deleted [deleted_at is null] is required on dataset:crm/public/customer, "
        "and dataset:dw/sales/customers derives from it: add a rule_scope of this rule on dataset:dw/sales/customers, "
        "with status holds if the process applies the rule and required if it does not"
    )


@pytest.mark.parametrize(
    "derivation", [pytest.param(region_finding(), id="field level"), pytest.param(table_finding(), id="dataset level")]
)
def test_derivation_from_a_source_with_a_required_rule_needs_a_scope_on_the_target(derivation: Payload) -> None:
    """
    Arrange: a source table on which a rule is required, and a return that derives the target table or one of its
    fields from it and states nothing about the rule on the target.
    Act: parse the return.
    Assert: it is refused with one line that names the rule, its expression, the source and the target.
    """
    assert problems_of(submit(return_of(derivation), soft_delete())) == (missing_scope(0),)


@pytest.mark.parametrize("status", ["holds", "required"])
def test_derivation_with_a_scope_of_the_rule_on_the_target_is_accepted(status: str) -> None:
    """
    Arrange: a source table on which a rule is required, and a return that derives a field of the target from it
    and states whether the rule holds or is still required on the target.
    Act: parse the return.
    Assert: it is accepted.
    """
    assert problems_of(submit(return_of(region_finding(), scope_finding(status)), soft_delete())) == ()


def test_scope_of_the_rule_that_the_atlas_holds_on_the_target_answers_the_rule() -> None:
    """
    Arrange: a source table on which a rule is required, an atlas that already holds the rule on the target, and a
    return that derives a field of the target from the source.
    Act: parse the return.
    Assert: it is accepted without a scope of its own.
    """
    held = RuleScope.model_validate(rule_scope("exclude-deleted", dataset("dw", "sales", "customers"), "holds"))

    assert problems_of(submit(return_of(region_finding()), soft_delete((held,)))) == ()


def test_undeclared_thing_gets_declared_things_of_the_same_name_as_a_suggestion() -> None:
    """
    Arrange: a return whose target field names a schema that the atlas does not hold, while the atlas declares a
    field of the same name in another schema.
    Act: parse the return.
    Assert: the problem names the finding and suggests the declared field.
    """
    finding = {
        **region_finding(),
        "statement": {
            "kind": "derivation",
            "target": field("dw", "public", "customers", "region"),
            "source": field("crm", "public", "customer", "postal_code"),
            "transformation": "transformation",
        },
    }

    assert problems_of(submit(return_of(finding))) == (
        "findings.0: field:dw/public/customers/region is not declared; "
        "declared with that name: field:dw/sales/customers/region",
    )


def test_every_problem_of_a_return_comes_back_at_once() -> None:
    """
    Arrange: a return with a quote outside its lines, a field that is not declared, and a derivation that leaves a
    required rule unanswered.
    Act: parse the return.
    Assert: all three problems come back, each with the index of its finding.
    """
    bad_quote = {**region_finding(), "quote": "left(postal_code, 2)"}
    undeclared = {
        **table_finding(),
        "statement": {
            "kind": "access",
            "process": process(system("dw"), "jobs", "load_customers"),
            "asset": dataset("crm", "public", "client"),
            "mode": "read",
        },
    }

    assert problems_of(submit(return_of(bad_quote, undeclared), soft_delete())) == (
        "findings.0: the quote is not in lines 3-3: 'left(postal_code, 2)'",
        "findings.1: dataset:crm/public/client is not declared",
        missing_scope(0),
    )
