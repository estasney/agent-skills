from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter, ValidationError

from agent_skills_mcp.atlas.boundary import Accepted, Refused
from agent_skills_mcp.atlas.claims import Person, Report
from agent_skills_mcp.atlas.declaration import ControlledStatement, accept_declarations
from agent_skills_mcp.atlas.glossary import GlossaryGrounding
from tests.atlas_payloads import Payload, category, concept, dataset, field, glossary, system


def grounding(
    parents: dict[str, frozenset[str]] | None = None,
    stated: dict[str, frozenset[str]] | None = None,
    homes: dict[str, frozenset[str]] | None = None,
) -> GlossaryGrounding:
    return GlossaryGrounding(
        parents=parents or {},
        stated_glossaries=stated or {},
        home_glossaries=homes or {},
        default_glossary="glossary:shop-0000",
    )


def statements(payloads: list[Payload]) -> tuple[ControlledStatement, ...]:
    return TypeAdapter(tuple[ControlledStatement, ...]).validate_python(payloads)


def declare(
    payloads: list[Payload], declared: set[str], glossaries: GlossaryGrounding | None = None
) -> Accepted | Refused:
    return accept_declarations(
        dict(enumerate(statements(payloads))),
        Report(kind="report", origin="data steward", content="The CRM holds customers in public.customer."),
        declared,
        glossaries or grounding(),
        Person(kind="person", name="steward"),
        datetime(2026, 12, 1, tzinfo=UTC),
    )


def test_system_with_its_dataset_and_field_is_accepted_in_one_submission() -> None:
    """
    Arrange: an empty atlas, and a system, a dataset of it and a field of the dataset in one submission.
    Act: accept the declarations.
    Assert: each becomes a claim whose evidence is the report, and so does the namespace on the path of the
    dataset.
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
            assert [claim.statement.kind for claim in claims] == ["system", "dataset", "field", "namespace"]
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
    Arrange: a field whose system neither the atlas nor the submission declares.
    Act: accept the declarations.
    Assert: it is refused and the problem names the statement and the missing system, which is not on the path.
    """
    result = declare([{"kind": "field", "ref": field("crm", "public", "customer", "customer_id")}], set())

    assert result == Refused(("statements.0: system:crm is not declared: add its declaration to the statements",))


@pytest.mark.parametrize(
    "statement",
    [
        pytest.param(
            {
                "kind": "derivation",
                "target": field("dw", "sales", "customers", "region"),
                "source": field("crm", "public", "customer", "postal_code"),
                "transformation": "transformation",
            },
            id="a derivation",
        ),
        pytest.param(
            {
                "kind": "meaning",
                "asset": field("crm", "public", "customer", "customer_id"),
                "concept": concept("customer"),
                "match": "exact",
            },
            id="a meaning",
        ),
        pytest.param(
            {
                "kind": "formula",
                "concept": concept("revenue"),
                "expression": "sum(amount)",
                "inputs": [field("dw", "sales", "orders", "amount")],
            },
            id="a formula",
        ),
    ],
)
def test_statement_that_needs_a_passage_is_not_a_controlled_statement(statement: Payload) -> None:
    """
    Arrange: a statement about how data flows, what data holds or how a concept is computed.
    Act: parse it as a controlled statement.
    Assert: parsing fails, so a report cannot carry it and a verifier can always open its source.
    """
    with pytest.raises(ValidationError, match="does not match any of the expected tags"):
        statements([statement])


@pytest.mark.parametrize(
    ("payload", "problem"),
    [
        pytest.param(
            {
                "kind": "category",
                "ref": category("sales", "region"),
                "name": "Region",
                "parent": category("hr", "unit"),
            },
            "the parent must be in glossary:sales",
            id="a parent in another glossary",
        ),
        pytest.param(
            {
                "kind": "category",
                "ref": category("sales", "region"),
                "name": "Region",
                "parent": category("sales", "region"),
            },
            "a category cannot be its own parent",
            id="its own parent",
        ),
    ],
)
def test_a_category_whose_parent_is_itself_or_in_another_glossary_does_not_parse(
    payload: Payload, problem: str
) -> None:
    """
    Arrange: a category declaration whose parent is the category itself, or a category of another glossary.
    Act: parse it as a controlled statement.
    Assert: parsing fails with the rule that it breaks.
    """
    with pytest.raises(ValidationError, match=problem):
        statements([payload])


def test_a_parent_chain_that_returns_to_the_category_is_refused() -> None:
    """
    Arrange: an atlas where sales/area holds sales/region, and a declaration that puts sales/area in sales/region.
    Act: accept the declaration.
    Assert: it is refused, and the problem names the category and its parent.
    """
    result = declare(
        [{"kind": "category", "ref": category("sales", "area"), "name": "Area", "parent": category("sales", "region")}],
        {"glossary:sales", "category:sales/area", "category:sales/region"},
        grounding(parents={"category:sales/region": frozenset({"category:sales/area"})}),
    )

    assert result == Refused(
        (
            "statements.0: the parent chain of category:sales/area through category:sales/region returns to "
            "category:sales/area: a category cannot hold itself",
        )
    )


def test_a_term_in_a_category_of_another_glossary_is_refused() -> None:
    """
    Arrange: a concept in the default glossary of its project, and a category of another glossary.
    Act: put the concept in the category.
    Assert: it is refused, and the problem names both glossaries.
    """
    result = declare(
        [{"kind": "concept_category", "concept": concept("customer"), "category": category("sales", "party")}],
        {"glossary:sales", "category:sales/party", "concept:customer"},
        grounding(homes={"concept:customer": frozenset({"glossary:shop-0000"})}),
    )

    assert result == Refused(
        (
            "statements.0: category:sales/party is in glossary:sales, and concept:customer is in glossary:shop-0000: "
            "use a category of the concept's own glossary",
        )
    )


def test_a_term_moved_to_a_glossary_in_the_same_submission_can_take_its_categories() -> None:
    """
    Arrange: a concept in the default glossary, a glossary, its category, and a glossary statement for the concept.
    Act: put the concept in the category in the same submission.
    Assert: each statement becomes a claim.
    """
    result = declare(
        [
            {"kind": "glossary", "ref": glossary("sales"), "name": "Sales"},
            {"kind": "category", "ref": category("sales", "party"), "name": "Party"},
            {"kind": "concept_glossary", "concept": concept("customer"), "glossary": glossary("sales")},
            {"kind": "concept_category", "concept": concept("customer"), "category": category("sales", "party")},
            {"kind": "abbreviation", "concept": concept("customer"), "text": "CUST"},
            {"kind": "usage", "concept": concept("customer"), "text": "Count each customer once."},
        ],
        {"concept:customer"},
        grounding(homes={"concept:customer": frozenset({"glossary:shop-0000"})}),
    )

    match result:
        case Accepted(claims=claims):
            assert [claim.statement.kind for claim in claims] == [
                "glossary",
                "category",
                "concept_glossary",
                "concept_category",
                "abbreviation",
                "usage",
            ]
        case Refused(problems=problems):
            pytest.fail(f"expected accepted claims, got {problems}")


def test_a_concept_declared_with_its_category_is_in_the_default_glossary_of_the_project() -> None:
    """
    Arrange: a category of the default glossary of the project, and a new concept.
    Act: declare the concept and put it in the category in one submission.
    Assert: both become claims, because a new concept is in the default glossary of the project.
    """
    result = declare(
        [
            {"kind": "concept", "ref": concept("customer"), "definition": "A party that buys."},
            {"kind": "concept_category", "concept": concept("customer"), "category": category("shop-0000", "party")},
        ],
        {"glossary:shop-0000", "category:shop-0000/party"},
    )

    assert isinstance(result, Accepted)
