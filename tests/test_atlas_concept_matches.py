from pathlib import Path

import pytest

from agent_skills_mcp.atlas.claims import Claim
from tests.atlas_db import fill
from tests.atlas_payloads import concept
from tests.conftest import ToolCaller
from tests.test_atlas_lookup_tools import reported


def build_concept_claims() -> list[Claim]:
    """Churn with an alias, a narrower churn related to it, customer, and lost-customer with no relation."""
    return [
        reported({"kind": "concept", "ref": concept("churn"), "definition": "A customer who stopped buying."}),
        reported({"kind": "concept", "ref": concept("voluntary-churn"), "definition": "Churn the customer chose."}),
        reported({"kind": "concept", "ref": concept("customer"), "definition": "A party that buys from the company."}),
        reported({"kind": "concept", "ref": concept("lost-customer"), "definition": "A customer who left."}),
        reported({"kind": "name", "subject": concept("churn"), "name": "attrition"}),
        reported(
            {
                "kind": "concept_relation",
                "subject": concept("voluntary-churn"),
                "relation": "narrower_than",
                "other": concept("churn"),
            }
        ),
    ]


@pytest.fixture
def concept_atlas(data_dir: Path) -> Path:
    fill(data_dir, claims=build_concept_claims())
    return data_dir


@pytest.mark.usefixtures("concept_atlas")
def test_proposal_lists_declared_concepts_that_share_a_name_word(call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas with churn, voluntary-churn, customer and lost-customer.
    Act: propose 'customer churn'.
    Assert: at most three candidates, each with its definition and the word that found it.
    """
    text = call_tool(
        "atlas_concept_matches", {"proposals": [{"name": "customer churn", "definition": "Customers who cancel."}]}
    )

    assert text.splitlines()[:4] == [
        "customer churn: Customers who cancel.",
        "  concept:customer | A party that buys from the company. | name word 'customer'",
        "  concept:lost-customer | A customer who left. | name word 'customer'",
        "  concept:churn | A customer who stopped buying. | name word 'churn'",
    ]
    assert text.splitlines()[-1].startswith("Search by meaning was not available")


@pytest.mark.usefixtures("concept_atlas")
def test_proposal_is_found_by_an_alias(call_tool: ToolCaller) -> None:
    """
    Arrange: churn has the name attrition.
    Act: propose attrition.
    Assert: churn is the candidate, found by name.
    """
    text = call_tool("atlas_concept_matches", {"proposals": [{"name": "attrition", "definition": "Lost customers."}]})

    assert text.splitlines()[1] == "  concept:churn | A customer who stopped buying. | name"


@pytest.mark.usefixtures("concept_atlas")
def test_proposal_without_candidates_says_no_match(call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas without an invoice concept.
    Act: propose invoice.
    Assert: the proposal says no match, and no line asks for a judgment.
    """
    text = call_tool("atlas_concept_matches", {"proposals": [{"name": "invoice", "definition": "A bill."}]})

    assert text.splitlines()[:2] == ["invoice: A bill.", "  no match"]
    assert "Judge each pair" not in text


@pytest.mark.usefixtures("concept_atlas")
def test_without_proposals_each_unrelated_pair_of_declared_concepts_is_listed_once(call_tool: ToolCaller) -> None:
    """
    Arrange: voluntary-churn is related to churn; customer and lost-customer are not related.
    Act: compare the declared concepts with each other.
    Assert: only customer and lost-customer, once. The related pair and each concept with itself are left out.
    """
    text = call_tool("atlas_concept_matches", {})

    assert text.splitlines()[:-1] == [
        "concept:customer: A party that buys from the company.",
        "  concept:lost-customer | A customer who left. | name",
        "Judge each pair as same, narrower, broader, related, attribute or distinct. "
        "The matcher records the pairs of declared concepts with atlas_submit_matches.",
    ]


def test_same_as_relation_removes_the_pair(call_tool: ToolCaller, data_dir: Path) -> None:
    """
    Arrange: customer and lost-customer, linked by a same_as relation.
    Act: compare the declared concepts with each other.
    Assert: no pair is left.
    """
    same = reported(
        {
            "kind": "concept_relation",
            "subject": concept("lost-customer"),
            "relation": "same_as",
            "other": concept("customer"),
        }
    )
    fill(data_dir, claims=[*build_concept_claims(), same])

    text = call_tool("atlas_concept_matches", {})

    assert text.splitlines()[0] == "No two declared concepts look alike."
