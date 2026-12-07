from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from agent_skills_mcp.atlas.relink import (
    LinkCandidate,
    LinkSearch,
    ProcessedDocument,
    find_link_candidates,
    names_document,
)
from tests.atlas_db import locate_project, plan_all
from tests.atlas_payloads import concept, system

type ToolCaller = Callable[[str, Mapping[str, object]], str]


def processed(document: str, text: str) -> ProcessedDocument:
    return ProcessedDocument(document=document, about=document, text=text, units=1)


def test_candidates_name_the_concept_or_match_by_meaning() -> None:
    """
    Arrange: a file that names churn, a rendering whose field a meaning search matched, and an unrelated file.
    Act: find the candidates for churn.
    Assert: the first two are listed with their reasons and matching lines; the unrelated file is left out.
    """
    documents = [
        processed("codebase:etl/churn.sql", "select id\n-- churned is not churn\nfrom crm.churn_view\n-- churn rate\n"),
        processed("dataset:shop/crm/customer", "dataset crm.customer\nfield id integer\nfield deleted_at\n"),
        processed("codebase:etl/log.py", "import logging\n"),
    ]

    found = find_link_candidates(documents, ["churn"], {"dataset:shop/crm/customer": ["deleted_at"]}, 3)

    assert found.candidates == (
        LinkCandidate(
            "codebase:etl/churn.sql",
            "codebase:etl/churn.sql",
            1,
            ("names the concept",),
            ((2, "-- churned is not churn"), (4, "-- churn rate")),
        ),
        LinkCandidate(
            "dataset:shop/crm/customer",
            "dataset:shop/crm/customer",
            1,
            ("meaning match: deleted_at",),
            ((3, "field deleted_at"),),
        ),
    )
    assert (found.searched, found.texts, found.not_extracted) == (3, ("churn",), ())


def test_named_documents_come_first_and_unknown_paths_are_reported() -> None:
    """
    Arrange: a file that names churn and a file in a folder the user named that does not name it.
    Act: find the candidates for churn with the folder and a file that was never extracted.
    Assert: the named file comes first, the other follows, and the unknown path is reported as not extracted.
    """
    documents = [
        processed("codebase:etl/churn.sql", "-- churn rate\n"),
        processed("codebase:etl/billing/end.sql", "update sub set ended_at = now()\n"),
    ]

    found = find_link_candidates(documents, ["churn"], {}, 3, ["billing/", "etl/lost.py"])

    assert found == LinkSearch(
        candidates=(
            LinkCandidate(
                "codebase:etl/billing/end.sql", "codebase:etl/billing/end.sql", 1, ("named by the user",), ()
            ),
            LinkCandidate(
                "codebase:etl/churn.sql", "codebase:etl/churn.sql", 1, ("names the concept",), ((1, "-- churn rate"),)
            ),
        ),
        searched=2,
        texts=("churn",),
        not_extracted=("etl/lost.py",),
    )


@pytest.mark.parametrize(
    ("named", "expected"),
    [
        ("etl/billing/end.sql", "names"),
        ("billing/end.sql", "names"),
        ("end.sql", "names"),
        ("billing", "names"),
        ("etl/", "names"),
        ("codebase:etl/billing/end.sql", "names"),
        ("nd.sql", "misses"),
        ("bill", "misses"),
        ("", "misses"),
    ],
)
def test_names_document(named: str, expected: str) -> None:
    """
    Arrange: a document key and a path the user named.
    Act: check whether the path names the document.
    Assert: a whole path, its end, or a folder that holds it names it; part of a word does not.
    """
    assert names_document("codebase:etl/billing/end.sql", named) is (expected == "names")


def test_relink_reopens_only_the_chosen_documents(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: two SQL files extracted and done, then the concept churn declared after the build.
    Act: list the link candidates, relink the file that names churn, claim its task, and relink again.
    Assert: only that file is listed and reopened, in a batch named after the concept whose claim lists the concept;
    a second relink while the batch is open and a document without a done unit are refused.
    """
    root = tmp_path / "etl"
    root.mkdir()
    (root / "lost.sql").write_text("-- churn: customers who left\nselect id from crm.customer\n", encoding="utf-8")
    (root / "load.sql").write_text("insert into dw.order select * from crm.order\n", encoding="utf-8")
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [{"kind": "codebase", "ref": {"kind": "codebase", "codebase": "etl"}}],
            "origin": "the user",
            "content": "etl loads the warehouse.",
            "agent": "Claude",
            "model": "opus",
        },
    )
    call_tool("atlas_add_sources", {**base, "home": "codebase:etl", "root": str(root), "patterns": ["*.sql"]})
    plan_all(call_tool, base)
    worker = {"kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"}
    for task_id in (1, 2):
        call_tool("atlas_claim_task", {**base, **worker})
        call_tool("atlas_submit_findings", {**base, "task_id": task_id, "findings": []})
    call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [
                {"kind": "concept", "ref": concept("churn"), "definition": "A customer who ended a subscription."}
            ],
            "origin": "user",
            "content": "churn is a customer who ended a subscription.",
            "agent": "Claude",
            "model": "opus",
        },
    )

    links = call_tool("atlas_concept_links", {**base, "concept": "concept:churn"})
    relinked = call_tool("atlas_relink", {**base, "concept": "concept:churn", "documents": ["codebase:etl/lost.sql"]})
    claimed = call_tool(
        "atlas_claim_task",
        {**base, "kind": "extract", "batch": "concept:churn", "agent": "atlas-extractor", "model": "haiku"},
    )
    with pytest.raises(ToolError) as again:
        call_tool("atlas_relink", {**base, "concept": "concept:churn", "documents": ["codebase:etl/load.sql"]})
    with pytest.raises(ToolError) as unknown:
        call_tool("atlas_relink", {**base, "concept": "concept:churn", "documents": ["codebase:etl/none.sql"]})
    left = call_tool(
        "atlas_claim_task",
        {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"},
    )

    assert links.splitlines()[:2] == [
        "codebase:etl/lost.sql | about codebase:etl | 1 units | names the concept",
        "  1: -- churn: customers who left",
    ]
    assert "load.sql" not in links
    assert "Searched 2 extracted documents for: churn." in links.splitlines()
    assert relinked == (
        "Opened 1 extract units (2 lines) of 1 documents in batch concept:churn. "
        "Run extractors on batch concept:churn, then atlas_plan_reviews and verifiers."
    )
    assert claimed.startswith("task 3: codebase:etl/lost.sql about codebase:etl\n")
    assert "declared: concept:churn" in claimed
    assert "batch concept:churn has open tasks" in str(again.value)
    assert "codebase:etl/none.sql has no done extract unit" in str(unknown.value)
    assert left == "Batch all has no extract task left. Stop."


def test_concept_links_refuses_an_undeclared_concept(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas with a system and no concept.
    Act: list link candidates for concept:churn.
    Assert: refused, naming the concept.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [{"kind": "system", "ref": system("shop")}],
            "origin": "the user",
            "content": "shop is our web shop.",
            "agent": "Claude",
            "model": "opus",
        },
    )

    with pytest.raises(ToolError) as refused:
        call_tool("atlas_concept_links", {**base, "concept": "concept:churn"})

    assert "concept:churn is not declared" in str(refused.value)
