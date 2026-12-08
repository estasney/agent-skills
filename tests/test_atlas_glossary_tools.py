import json
import zipfile
from pathlib import Path

import pytest

from tests.atlas_db import locate_project
from tests.atlas_payloads import Payload, category, concept, glossary
from tests.conftest import ToolCaller
from tests.test_atlas_track_tools import refusal


def declare(call_tool: ToolCaller, project: str, statements: list[Payload]) -> str:
    return call_tool(
        "atlas_declare",
        {
            "project": project,
            "statements": statements,
            "origin": "the user",
            "content": "the data team said so",
            "agent": "claude",
            "model": "opus",
        },
    )


def finance_statements() -> list[Payload]:
    """A glossary with a category and a subcategory, and a concept moved into it with each term field."""
    return [
        {"kind": "glossary", "ref": glossary("finance"), "name": "Finance"},
        {"kind": "category", "ref": category("finance", "revenue"), "name": "Revenue"},
        {
            "kind": "category",
            "ref": category("finance", "recurring"),
            "name": "Recurring revenue",
            "parent": category("finance", "revenue"),
        },
        {"kind": "concept", "ref": concept("mrr"), "definition": "Revenue that repeats each month."},
        {"kind": "concept_glossary", "concept": concept("mrr"), "glossary": glossary("finance")},
        {"kind": "concept_category", "concept": concept("mrr"), "category": category("finance", "recurring")},
        {"kind": "abbreviation", "concept": concept("mrr"), "text": "MRR"},
        {"kind": "usage", "concept": concept("mrr"), "text": "Report it at the end of each month."},
        {"kind": "description", "subject": concept("mrr"), "text": "Monthly recurring revenue."},
    ]


@pytest.fixture
def project(tmp_path: Path, call_tool: ToolCaller) -> str:
    return locate_project(call_tool, tmp_path / "Shop")


def test_locate_declares_the_default_glossary_of_a_new_project(call_tool: ToolCaller, project: str) -> None:
    """
    Arrange: an empty atlas.
    Act: locate a working directory, then ask about the glossary that its project id names.
    Assert: the default glossary is declared by the script locate, with the project id as its name.
    """
    about = call_tool("atlas_about", {"key": f"glossary:{project.lower()}"})

    assert f"declared glossary:{project.lower()} named '{project}'" in about
    assert "unverified by script locate" in about


def test_declare_records_each_glossary_statement(call_tool: ToolCaller, project: str) -> None:
    """
    Arrange: a located project.
    Act: declare a glossary, two categories, a concept with its glossary, category, abbreviation and usage.
    Assert: each statement is recorded as a claim.
    """
    declared = declare(call_tool, project, finance_statements())

    assert declared.startswith(f"Recorded {len(finance_statements())} claims")


def test_concept_shows_its_glossary_categories_and_term_fields(call_tool: ToolCaller, project: str) -> None:
    """
    Arrange: a concept in a declared glossary and category, with an abbreviation, a usage and a description.
    Act: ask for the concept.
    Assert: the definition part shows the term fields, and the glossary part shows the glossary and the category.
    """
    declare(call_tool, project, finance_statements())

    text = call_tool("atlas_concept", {"key": "concept:mrr"})

    assert "  concept:mrr is abbreviated 'MRR'" in text
    assert "  concept:mrr usage: Report it at the end of each month." in text
    assert "  concept:mrr is in glossary:finance" in text
    assert "  concept:mrr is in category:finance/recurring" in text


def test_concept_without_a_glossary_statement_shows_the_default_glossary(call_tool: ToolCaller, project: str) -> None:
    """
    Arrange: a concept that no glossary statement places.
    Act: ask for the concept.
    Assert: the glossary part names the default glossary of the project.
    """
    declare(call_tool, project, [{"kind": "concept", "ref": concept("churn"), "definition": "A customer who left."}])

    text = call_tool("atlas_concept", {"key": "concept:churn"})

    assert f"  concept:churn is in glossary:{project.lower()}, the default glossary of its project" in text


def test_about_a_category_shows_its_parent_and_its_terms(call_tool: ToolCaller, project: str) -> None:
    """
    Arrange: a subcategory with a term.
    Act: ask about the subcategory.
    Assert: its declaration with the parent and the statement that places the term are listed.
    """
    declare(call_tool, project, finance_statements())

    about = call_tool("atlas_about", {"key": "category:finance/recurring"})

    assert "category:finance/revenue" in about
    assert "concept:mrr is in category:finance/recurring" in about


def test_find_reaches_a_concept_by_its_abbreviation_and_a_category_by_its_name(
    call_tool: ToolCaller, project: str
) -> None:
    """
    Arrange: a concept with an abbreviation, and a category with a name.
    Act: find each by those words.
    Assert: the concept and the category are found.
    """
    declare(call_tool, project, finance_statements())

    by_abbreviation = call_tool("atlas_find", {"text": "MRR"})
    by_category = call_tool("atlas_find", {"text": "Recurring revenue"})

    assert "concept:mrr" in by_abbreviation
    assert "category:finance/recurring" in by_category


def test_query_and_schema_reach_the_glossary_tables(call_tool: ToolCaller, project: str) -> None:
    """
    Arrange: the finance glossary.
    Act: read the schema, and select the categories of a concept with their parents.
    Assert: the schema lists each new table, and the query returns the category and its parent.
    """
    declare(call_tool, project, finance_statements())

    schema = call_tool("atlas_schema", {})
    rows = call_tool(
        "atlas_query",
        {
            "sql": "select category.category, category.parent from concept_category"
            " join category on category.category = concept_category.category where concept_category.concept = :key",
            "parameters": {"key": "concept:mrr"},
        },
    )

    for table in ("glossary", "category", "concept_glossary", "concept_category", "abbreviation", "usage"):
        assert f"\n{table}" in f"\n{schema}"
    assert "category:finance/recurring" in rows
    assert "category:finance/revenue" in rows


def test_declare_refuses_a_parent_chain_that_returns(call_tool: ToolCaller, project: str) -> None:
    """
    Arrange: two categories, the second under the first.
    Act: declare the first again under the second.
    Assert: the declaration is refused with the cycle.
    """
    declare(call_tool, project, finance_statements()[:3])

    refused = refusal(
        call_tool,
        "atlas_declare",
        {
            "project": project,
            "statements": [
                {
                    "kind": "category",
                    "ref": category("finance", "revenue"),
                    "name": "Revenue",
                    "parent": category("finance", "recurring"),
                }
            ],
            "origin": "the user",
            "content": "revenue is under recurring",
            "agent": "claude",
            "model": "opus",
        },
    )

    assert "returns to category:finance/revenue" in refused


def test_declare_refuses_a_term_in_a_category_of_another_glossary(call_tool: ToolCaller, project: str) -> None:
    """
    Arrange: a category of the finance glossary, and a concept in the default glossary.
    Act: place the concept in the category.
    Assert: the statement is refused, and the problem names both glossaries.
    """
    declare(call_tool, project, finance_statements()[:2])
    declare(call_tool, project, [{"kind": "concept", "ref": concept("churn"), "definition": "A customer who left."}])

    refused = refusal(
        call_tool,
        "atlas_declare",
        {
            "project": project,
            "statements": [
                {"kind": "concept_category", "concept": concept("churn"), "category": category("finance", "revenue")}
            ],
            "origin": "the user",
            "content": "churn is revenue",
            "agent": "claude",
            "model": "opus",
        },
    )

    assert "category:finance/revenue is in glossary:finance" in refused
    assert f"glossary:{project.lower()}" in refused


def test_export_writes_the_glossary_category_and_term(call_tool: ToolCaller, project: str, tmp_path: Path) -> None:
    """
    Arrange: the finance glossary with a categorized term.
    Act: export the atlas.
    Assert: validation passes, and the archive holds the glossary, both categories and the term.
    """
    declare(call_tool, project, finance_statements())
    archive = tmp_path / "atlas.zip"

    result = call_tool("atlas_export", {"path": str(archive)})

    assert result.splitlines()[-1] == "validation: passed"
    with zipfile.ZipFile(archive) as opened:
        written = [json.loads(opened.read(name)) for name in opened.namelist() if name.endswith(".json")]
    types = json.dumps(written)
    for type_name in ("AtlasGlossary", "AtlasGlossaryCategory", "AtlasGlossaryTerm"):
        assert f'"{type_name}"' in types


def test_declare_accepts_a_category_before_the_declaration_of_its_glossary(call_tool: ToolCaller, project: str) -> None:
    """
    Arrange: a located project.
    Act: declare a category, then in the same call the glossary that holds it.
    Assert: both statements are recorded.
    """
    declared = declare(
        call_tool,
        project,
        [
            {"kind": "category", "ref": category("finance", "revenue"), "name": "Revenue"},
            {"kind": "glossary", "ref": glossary("finance"), "name": "Finance"},
        ],
    )

    assert declared.startswith("Recorded 2 claims")


def test_declare_accepts_a_concept_category_before_the_concept_glossary_statement(
    call_tool: ToolCaller, project: str
) -> None:
    """
    Arrange: the finance glossary with a category, and a concept in the default glossary.
    Act: put the concept in the category, then in the same call move it to the finance glossary.
    Assert: both statements are recorded.
    """
    declare(call_tool, project, finance_statements()[:2])
    declare(call_tool, project, [{"kind": "concept", "ref": concept("churn"), "definition": "A customer who left."}])

    declared = declare(
        call_tool,
        project,
        [
            {"kind": "concept_category", "concept": concept("churn"), "category": category("finance", "revenue")},
            {"kind": "concept_glossary", "concept": concept("churn"), "glossary": glossary("finance")},
        ],
    )

    assert declared.startswith("Recorded 2 claims")
