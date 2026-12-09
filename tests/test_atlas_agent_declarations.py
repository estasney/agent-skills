"""An extractor and a verifier declare systems, codebases, concepts, glossaries, classifications and persons."""

import json
import re
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import select

from agent_skills_mcp.atlas import orm
from tests.atlas_db import Atlases, locate_project, plan_all
from tests.atlas_payloads import Payload
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import refusal, task_id_of
from tests.test_atlas_path_containers import container_claims, extract

GLOSSARY_NOTES = (
    "Customer churn is the share of customers who stop buying in a month.",
    "The Sales glossary holds the terms of the sales team.",
    "PII: personal data that names a person.",
    "Ann Lee owns the order data.",
    "The warehouse database holds the orders table.",
    "The billing codebase holds the invoice jobs.",
)


def notes(call_tool: ToolCaller, tmp_path: Path) -> dict[str, object]:
    """A codebase etl with one file of notes, planned as one extract task of the batch all."""
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [{"kind": "codebase", "ref": "codebase:etl"}],
            "origin": "user",
            "content": "etl holds the notes of the data team.",
            "agent": "claude",
            "model": "opus",
        },
    )
    root = tmp_path / "etl"
    root.mkdir(parents=True)
    (root / "notes.md").write_text("\n".join(GLOSSARY_NOTES) + "\n", encoding="utf-8")
    call_tool("atlas_add_sources", {**base, "home": "codebase:etl", "root": str(root), "patterns": ["*.md"]})
    plan_all(call_tool, base)
    return base


def on_line(line: int, statement: Payload) -> Payload:
    return {"statement": statement, "first_line": line, "last_line": line, "quote": GLOSSARY_NOTES[line - 1]}


def churn() -> Payload:
    return on_line(
        1,
        {
            "kind": "concept",
            "ref": "concept:churn",
            "definition": "The share of customers who stop buying in a month.",
        },
    )


def sales() -> Payload:
    return on_line(2, {"kind": "glossary", "ref": "glossary:sales", "name": "Sales"})


def new_kinds() -> list[tuple[list[Payload], str]]:
    """For each kind that a reader can now state: the findings that state it, last the one of that kind."""
    return [
        ([on_line(5, {"kind": "system", "ref": "system:warehouse"})], "system"),
        ([on_line(6, {"kind": "codebase", "ref": "codebase:billing"})], "codebase"),
        ([churn()], "concept"),
        ([sales()], "glossary"),
        (
            [
                on_line(
                    3,
                    {
                        "kind": "classification",
                        "ref": "classification:pii",
                        "name": "PII",
                        "description": "Personal data that names a person.",
                    },
                )
            ],
            "classification",
        ),
        ([on_line(4, {"kind": "person", "ref": "person:ann-lee", "name": "Ann Lee"})], "person"),
        (
            [
                churn(),
                sales(),
                on_line(2, {"kind": "concept_glossary", "concept": "concept:churn", "glossary": "glossary:sales"}),
            ],
            "concept_glossary",
        ),
    ]


def claim_states(directory: Path, kind: str) -> list[str | None]:
    """The state of each claim of the kind that the extractor made."""
    with Atlases() as atlases, atlases.open(directory).reader.connect() as connection:
        return list(
            connection.scalars(
                select(orm.Claim.state).where(orm.Claim.kind == kind, orm.Claim.producer_name == "atlas-extractor")
            )
        )


def submit_refused(call_tool: ToolCaller, base: dict[str, object], findings: list[Payload]) -> list[str]:
    """The lines of the refusal of an extract submission."""
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "h"}
    )
    return refusal(
        call_tool, "atlas_submit_findings", {**base, "task_id": task_id_of(claimed), "findings": findings}
    ).splitlines()


@pytest.mark.parametrize(("findings", "kind"), new_kinds(), ids=[kind for _, kind in new_kinds()])
def test_a_reader_states_each_kind_that_only_a_person_stated_before(
    tmp_path: Path, call_tool: ToolCaller, findings: list[Payload], kind: str
) -> None:
    """
    Arrange: one extract task of a file of notes.
    Act: submit findings with passages that state a system, a codebase, a concept, a glossary, a classification, a
    person, or a concept in a glossary.
    Assert: each finding is accepted, and the claim of the kind is in force.
    """
    base = notes(call_tool, tmp_path)

    answer = extract(call_tool, base, findings)

    assert answer.splitlines()[0] == (
        f"Accepted {len(findings)} new claim{'s' if len(findings) > 1 else ''} and 0 findings that the atlas held "
        "already. Task done."
    )
    assert claim_states(tmp_path, kind) == ["unverified"]


def test_a_concept_that_a_reader_declares_without_a_glossary_is_in_the_default_glossary(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: one extract task of a file of notes.
    Act: declare the concept churn with its definition and no glossary statement, then look it up and export.
    Assert: the lookup names the default glossary of the project, and the export anchors the term in it.
    """
    base = notes(call_tool, tmp_path)
    default = "-".join(re.findall("[a-z0-9]+", str(base["project"]).lower()))
    archive = tmp_path / "atlas.zip"

    extract(call_tool, base, [churn()])
    text = call_tool("atlas_concept", {**base, "key": "concept:churn"})
    exported = call_tool("atlas_export", {**base, "path": str(archive)})

    assert f"  concept:churn is in glossary:{default}, the default glossary of its project" in text
    assert exported.splitlines()[-1] == "validation: passed"
    with zipfile.ZipFile(archive) as opened:
        order = json.loads(opened.read("atlas-export-order.json"))
        entities = [json.loads(opened.read(f"{guid}.json"))["entity"] for guid in order]
    glossaries = {
        entity["guid"]: entity["attributes"]["qualifiedName"]
        for entity in entities
        if entity.get("typeName") == "AtlasGlossary"
    }
    (term,) = (entity for entity in entities if entity.get("typeName") == "AtlasGlossaryTerm")
    assert glossaries[term["relationshipAttributes"]["anchor"]["guid"]] == f"glossary:{default}"


def test_a_dataset_names_a_system_that_the_same_submission_declares(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: one extract task of a file of notes, and no system declared.
    Act: declare the system warehouse and its dataset orders in one submission.
    Assert: both are accepted, and the atlas states no path container for the system that the submission declares.
    """
    base = notes(call_tool, tmp_path)

    answer = extract(
        call_tool,
        base,
        [
            on_line(5, {"kind": "system", "ref": "system:warehouse"}),
            on_line(5, {"kind": "dataset", "ref": "dataset:warehouse/orders"}),
        ],
    )

    assert answer == "Accepted 2 new claims and 0 findings that the atlas held already. Task done."
    assert container_claims(tmp_path) == {}


@pytest.mark.parametrize(
    ("statement", "problem"),
    [
        pytest.param(
            {"kind": "authority", "subject": "person:ann-lee", "authority": "authoritative"},
            "findings.0: a finding cannot state an authority: only the user states the authority of a person",
            id="authority",
        ),
        pytest.param(
            {"kind": "same_as", "merged": "concept:churn", "kept": "concept:attrition"},
            "findings.0: a finding cannot state a same_as merge: a reader does not merge two keys",
            id="same_as",
        ),
    ],
)
def test_a_reader_cannot_state_an_authority_or_a_merge(
    tmp_path: Path, call_tool: ToolCaller, statement: Payload, problem: str
) -> None:
    """
    Arrange: one extract task of a file of notes.
    Act: submit a finding of an authority, or of a same-as statement, with a passage.
    Assert: the finding is refused with a problem line that says in words why.
    """
    base = notes(call_tool, tmp_path)

    lines = submit_refused(call_tool, base, [on_line(4, statement)])

    assert f"- {problem}" in lines


@pytest.mark.parametrize(("findings", "kind"), new_kinds(), ids=[kind for _, kind in new_kinds()])
def test_a_quote_that_the_lines_do_not_hold_is_refused_for_each_new_kind(
    tmp_path: Path, call_tool: ToolCaller, findings: list[Payload], kind: str
) -> None:
    """
    Arrange: one extract task of a file of notes.
    Act: submit the findings of the kind, the last of which quotes words that its line does not hold.
    Assert: that finding is refused with the quote problem, and no claim of the kind is added.
    """
    base = notes(call_tool, tmp_path)
    position = len(findings) - 1
    wrong = {**findings[position], "quote": "words that no line holds"}

    lines = submit_refused(call_tool, base, [*findings[:position], wrong])

    line = findings[position]["first_line"]
    assert f"- findings.{position}: the quote is not in lines {line}-{line}: 'words that no line holds'" in lines
    assert claim_states(tmp_path, kind) == []


def test_a_verifier_that_states_the_same_concept_upholds_the_claim_of_the_extractor(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an extractor declared the concept churn from a line of notes.
    Act: plan the reviews, and submit the same concept declaration as the verifier.
    Assert: the verifier upholds the claim of the extractor, and the claim is upheld.
    """
    base = notes(call_tool, tmp_path)
    extract(call_tool, base, [churn()])
    call_tool("atlas_plan_reviews", base)
    review = call_tool(
        "atlas_claim_task", {**base, "kind": "review", "batch": "all", "agent": "atlas-verifier", "model": "opus"}
    )

    reviewed = call_tool("atlas_submit_findings", {**base, "task_id": task_id_of(review), "findings": [churn()]})

    assert reviewed.splitlines()[0] == (
        "Upheld 1 claim and added 0. The atlas held 1 finding of yours already. Task done."
    )
    assert claim_states(tmp_path, "concept") == ["upheld"]


def test_a_reader_cannot_declare_a_codebase_of_another_project(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: another project that declared the codebase billing, and one extract task of a file of notes.
    Act: submit a declaration of the codebase billing with a passage.
    Assert: the finding is refused with a problem that says that the codebase belongs to another project.
    """
    other = locate_project(call_tool, tmp_path / "other")
    call_tool(
        "atlas_declare",
        {
            "project": other,
            "statements": [{"kind": "codebase", "ref": "codebase:billing"}],
            "origin": "user",
            "content": "billing holds the invoice jobs.",
            "agent": "claude",
            "model": "opus",
        },
    )
    base = notes(call_tool, tmp_path / "notes")

    lines = submit_refused(call_tool, base, [on_line(6, {"kind": "codebase", "ref": "codebase:billing"})])

    assert "- findings.0: codebase:billing belongs to another project" in lines
