import re
from datetime import UTC, datetime
from pathlib import Path
from typing import assert_never

import pytest
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from agent_skills_mcp.atlas import orm
from tests.atlas_db import Atlases, locate_project
from tests.atlas_payloads import Payload
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import refusal, task_id_of
from tests.test_atlas_open_forms import claimed_extract, declare, found, planned_shop
from tests.test_atlas_open_lists import ExportedEntity, exported_entities
from tests.test_atlas_path_containers import declared_field, loads

ROUTINE = "process:system:shop/crm/total_of"
PARAMETER = "parameter:total_of_amount"
HOMES = {
    "report:shop_sales": "system:shop",
    "schema_note:crm": "namespace:shop/crm",
    "checkpoint:customer_load": "dataset:shop/crm/customer",
    PARAMETER: ROUTINE,
}


def homed_shop(call_tool: ToolCaller, tmp_path: Path, *more: Payload) -> tuple[dict[str, object], str]:
    """
    The shop with its catalog and a concept. An extractor declares a namespace, a routine, an open element in each
    kind of home and one without, with the statements of `more`. Returns the base arguments and the answer.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    planned_shop(call_tool, base, tmp_path)
    declare(call_tool, base, [{"kind": "concept", "ref": "concept:order total", "definition": "The sum of an order."}])
    statements: list[Payload] = [
        {"kind": "namespace", "ref": "namespace:shop/crm"},
        {"kind": "process", "ref": ROUTINE},
        *({"kind": "open_element", "ref": key, "home": home} for key, home in HOMES.items()),
        {"kind": "open_element", "ref": "loose end:nowhere"},
        *more,
    ]
    answer = call_tool(
        "atlas_submit_findings",
        {
            **base,
            "task_id": task_id_of(claimed_extract(call_tool, base)),
            "findings": [found(statement, 1, "select id") for statement in statements],
        },
    )
    return base, answer


def containers(directory: Path) -> dict[str, str | None]:
    with Atlases() as atlases, atlases.open(directory).reader.connect() as connection:
        return dict(connection.execute(select(orm.Thing.key, orm.Thing.container)).all())


class Linked(BaseModel):
    """One end that an exported entity links to, with the type of the relationship."""

    model_config = ConfigDict(extra="allow")

    relationship_type: str = Field(alias="relationshipType")
    unique_attributes: dict[str, str] = Field(alias="uniqueAttributes")


class Related(BaseModel):
    """The relationship attributes of an exported entity."""

    model_config = ConfigDict(extra="allow")

    relationship_attributes: dict[str, Linked | list[Linked]] = Field(alias="relationshipAttributes")


def related(entity: ExportedEntity) -> list[Linked]:
    """Each end that the entity links to, from its relationship attributes."""
    ends: list[Linked] = []
    for linked in Related.model_validate(entity.model_dump(by_alias=True)).relationship_attributes.values():
        match linked:
            case list():
                ends.extend(linked)
            case Linked():
                ends.append(linked)
            case _:
                assert_never(linked)
    return ends


def test_an_open_element_takes_a_home_of_each_kind_or_none(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop with a namespace and a routine.
    Act: declare an open element with a system, a namespace, a dataset and a process as home, and one without.
    Assert: each is recorded with its home as the container of its thing, the one without has none, and the lookup
    shows the home on its own line.
    """
    base, answer = homed_shop(call_tool, tmp_path)

    held = containers(tmp_path)
    about = call_tool("atlas_about", {**base, "key": PARAMETER})

    assert answer.startswith("Accepted 7 new claims")
    assert {key: held[key] for key in HOMES} == HOMES
    assert held["loose_end:nowhere"] is None
    assert f"{PARAMETER} is in {ROUTINE}" in about


def test_an_open_element_with_an_undeclared_home_is_refused(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop with its catalog.
    Act: declare an open element whose home is a dataset that nobody declared.
    Assert: the declaration is refused as a mention of an undeclared thing.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    planned_shop(call_tool, base, tmp_path)

    answer = refusal(
        call_tool,
        "atlas_declare",
        {
            **base,
            "statements": [{"kind": "open_element", "ref": "checkpoint:x", "home": "dataset:shop/crm/nothing"}],
            "origin": "user",
            "content": "A checkpoint.",
            "agent": "claude",
            "model": "opus",
        },
    )

    assert "dataset:shop/crm/nothing is not declared" in answer


def test_a_routine_parameter_is_a_formula_input_and_the_export_gives_each_home(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with an open element in each kind of home, the routine parameter among them.
    Act: an extractor states a formula whose inputs are a field and the parameter, and the atlas is exported.
    Assert: the formula is accepted; the export passes validation, links each home to its open element, links the
    formula to the parameter, and links no home to the element without one.
    """
    formula: Payload = {
        "kind": "formula",
        "concept": "concept:order total",
        "expression": "id + amount",
        "inputs": ["field:shop/crm/customer/id", "parameter:Total Of Amount"],
    }

    _, accepted = homed_shop(call_tool, tmp_path, formula)
    entities = exported_entities(call_tool, tmp_path / "atlas.zip")
    links = {
        (link.relationship_type, frozenset({key, link.unique_attributes["qualifiedName"]}))
        for key, entity in entities.items()
        for link in related(entity)
    }
    homed = {pair for relation, pair in links if relation == "dataatlas_open_element_home"}

    assert accepted.startswith("Accepted 8 new claims and 0 findings that the atlas held already.")
    assert homed == {frozenset({key, home}) for key, home in HOMES.items()}
    assert any(relation == "dataatlas_formula_parameters" and PARAMETER in pair for relation, pair in links)


def test_a_worker_that_holds_a_task_gets_it_again(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: two extract tasks of one batch.
    Act: one worker claims twice, then another worker claims, then the first worker submits.
    Assert: the second claim gives the first task again after a first line that says so and since when the lease
    runs; the other worker gets the other task; the first worker's submission ends its task.
    """
    base = loads(call_tool, tmp_path, 2)
    worker = {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "h"}

    before = datetime.now(UTC).replace(microsecond=0)
    first = call_tool("atlas_claim_task", worker)
    again = call_tool("atlas_claim_task", worker)
    other = call_tool("atlas_claim_task", {**worker, "model": "other"})
    done = call_tool(
        "atlas_submit_findings",
        {**base, "task_id": task_id_of(first), "findings": [declared_field("amount")]},
    )

    lines = again.splitlines()
    held = re.fullmatch(
        f"You hold task {task_id_of(first)} already, since (.+), so this is that task again and no second task. "
        "Submit its findings before you claim the next task.",
        lines[0],
    )
    if held is None:
        pytest.fail(f"no held task line: {lines[0]}")
    assert before <= datetime.fromisoformat(held[1]) <= datetime.now(UTC)
    assert lines[1:] == first.splitlines()
    assert task_id_of(other) != task_id_of(first)
    assert done.splitlines()[0] == "Accepted 1 new claim and 0 findings that the atlas held already. Task done."


def test_a_key_of_a_wrong_kind_is_refused_in_words_at_the_place_the_worker_wrote(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with its catalog and an extract task.
    Act: submit an open element whose home is a codebase, a category whose parent is a field, and a formula whose
    input is a dataset.
    Assert: each is refused with one problem line. The line names the argument, the position and the field as the
    worker wrote them, then the key forms that the place takes and the kind of the key given. No line holds a part
    or a problem that the parsing library adds.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    planned_shop(call_tool, base, tmp_path)
    task = {**base, "task_id": task_id_of(claimed_extract(call_tool, base))}
    statements: list[Payload] = [
        {"kind": "open_element", "ref": "checkpoint:y", "home": "codebase:etl"},
        {"kind": "category", "ref": "category:g/c", "name": "C", "parent": "field:shop/crm/customer/id"},
        {"kind": "formula", "concept": "concept:x", "expression": "1", "inputs": ["dataset:shop/crm/customer"]},
    ]

    answer = refusal(
        call_tool,
        "atlas_submit_findings",
        {**task, "findings": [found(statement, 1, "select id") for statement in statements]},
    )

    assert [line for line in answer.splitlines() if line.startswith("- ")] == [
        "- findings.0.statement.open_element.home: must be system:<system> or namespace:<system>/<name>/... or "
        "dataset:<system>/<name>/... or process:<system or codebase key>/<name>/... or <kind>:<name>, not the key "
        "of a codebase",
        "- findings.1.statement.category.parent: must be category:<glossary>/<category>, 'category:', the name of "
        "its glossary, '/' and the name of the category, each as written, not the key of a field",
        "- findings.2.statement.formula.inputs.0: must be field:<system>/<dataset names>/<field> or <kind>:<name>, "
        "not the key of a dataset",
    ]


def test_an_open_element_with_two_homes_is_in_the_home_that_precedence_selects(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with its catalog; an extractor declares an open element in a dataset.
    Act: a user declares the same element in the system.
    Assert: the thing row, the lookups of both homes and the export each give the system as the one home.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    planned_shop(call_tool, base, tmp_path)
    call_tool(
        "atlas_submit_findings",
        {
            **base,
            "task_id": task_id_of(claimed_extract(call_tool, base)),
            "findings": [
                found(
                    {"kind": "open_element", "ref": "checkpoint:x", "home": "dataset:shop/crm/customer"}, 1, "select id"
                )
            ],
        },
    )

    declare(call_tool, base, [{"kind": "open_element", "ref": "checkpoint:x", "home": "system:shop"}])

    entities = exported_entities(call_tool, tmp_path / "atlas.zip")
    homed = {
        frozenset({key, link.unique_attributes["qualifiedName"]})
        for key, entity in entities.items()
        for link in related(entity)
        if link.relationship_type == "dataatlas_open_element_home"
    }
    assert containers(tmp_path)["checkpoint:x"] == "system:shop"
    assert "checkpoint:x" in call_tool("atlas_about", {**base, "key": "system:shop"})
    assert "checkpoint:x" not in call_tool("atlas_about", {**base, "key": "dataset:shop/crm/customer"})
    assert homed == {frozenset({"checkpoint:x", "system:shop"})}
