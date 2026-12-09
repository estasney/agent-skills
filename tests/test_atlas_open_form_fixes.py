import json
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.claims import Person, Reason, Rejected
from tests.atlas_db import build_test_project, fill, locate_project
from tests.atlas_payloads import Payload, system
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import refusal, task_id_of
from tests.test_atlas_export import from_user, moment, read_in, shop
from tests.test_atlas_open_forms import claimed_extract, found, planned_shop
from tests.test_atlas_open_lists import ExportedEntity, exported_entities

PRODUCT = "data_product:customer_360"


def declared_by_a_person_and_an_agent(data_dir: Path) -> tuple[str, str]:
    """The shop, and one open element that a person declares first and an agent declares from a document."""
    by_user = from_user({"kind": "open_element", "ref": PRODUCT})
    by_agent = read_in({"kind": "open_element", "ref": PRODUCT}, "docs/products.md")
    fill(data_dir, [*shop(), by_user, by_agent])
    return by_user.id, by_agent.id


def test_an_open_element_stays_declared_while_another_declaration_is_in_force(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an open element that a person and an agent declare, the person's claim holding its thing row.
    Act: a person rejects the claim that holds the row, then declares an open field value of the element.
    Assert: the thing row is built again from the agent's claim, the field value is recorded, and the lookup finds
    the element.
    """
    by_user, _ = declared_by_a_person_and_an_agent(data_dir)
    project = build_test_project().id

    call_tool(
        "atlas_record_verdicts",
        {
            "project": project,
            "judgments": [{"outcome": "rejected", "claim": by_user, "reason": "not_stated"}],
            "person": "ann",
        },
    )
    declared = call_tool(
        "atlas_declare",
        {
            "project": project,
            "statements": [{"kind": "open_field", "element": PRODUCT, "field_name": "owner team", "value": "growth"}],
            "origin": "user",
            "content": "Customer 360 belongs to the growth team.",
            "agent": "claude",
            "model": "opus",
        },
    )
    things = call_tool("atlas_query", {"sql": "select key from thing order by 1"})
    about = call_tool("atlas_about", {"key": PRODUCT})

    assert PRODUCT in things.splitlines()
    assert declared == "Recorded 1 claims."
    assert "owner_team: growth" in about


def entities_of_type(entities: dict[str, ExportedEntity], type_name: str) -> list[ExportedEntity]:
    return [entity for entity in entities.values() if entity.model_dump(by_alias=True).get("typeName") == type_name]


def text_of(entity: ExportedEntity) -> str:
    return entity.model_dump_json(by_alias=True)


CUSTOMER = "dataset:crm/public/customer"
COPY = "dataset:crm/public/customer_copy"


def test_an_open_field_value_of_any_name_and_length_is_an_entity_that_passes_validation(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with open field values of a dataset: a field name in Cyrillic, a field name longer than an
    Atlas custom attribute key, and a value longer than an Atlas custom attribute value.
    Act: export it.
    Assert: the archive passes validation; each value is an open field value entity with the key of its element, its
    field name and its value as written, linked to the dataset entity; the dataset has no custom attribute for them.
    """
    long_name = "a field name that is longer than the limit of fifty characters"
    long_value = "v" * 600
    values = [
        from_user({"kind": "open_field", "element": CUSTOMER, "field_name": "Владелец", "value": "отдел продаж"}),
        from_user({"kind": "open_field", "element": CUSTOMER, "field_name": long_name, "value": "x"}),
        from_user({"kind": "open_field", "element": CUSTOMER, "field_name": "notes", "value": long_value}),
    ]
    fill(data_dir, [*shop(), *values])

    entities = exported_entities(call_tool, tmp_path / "atlas.zip")

    held = sorted(
        (entity.attributes["element_key"], entity.attributes["field_name"], entity.attributes["value"])
        for entity in entities_of_type(entities, "dataatlas_open_field_value")
    )
    assert held == sorted(
        [
            (CUSTOMER, "владелец", "отдел продаж"),
            (CUSTOMER, long_name.replace(" ", "_"), "x"),
            (CUSTOMER, "notes", long_value),
        ]
    )
    assert all(
        "dataatlas_open_field_value_element" in text_of(entity)
        for entity in entities_of_type(entities, "dataatlas_open_field_value")
    )
    assert not [key for key in entities[CUSTOMER].custom_attributes if key.startswith("open_")]


def test_two_open_relations_of_one_pair_and_a_relation_to_itself_are_each_an_entity(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with two open relations of different kinds from one dataset to another, and an open relation
    from a dataset to itself.
    Act: export it.
    Assert: the archive passes validation and holds three open relation entities, each with its kind and the keys
    of its ends, linked to each end.
    """
    relations = [
        from_user({"kind": "open_relation", "subject": COPY, "relation": "copies", "other": CUSTOMER}),
        from_user({"kind": "open_relation", "subject": COPY, "relation": "replaces", "other": CUSTOMER}),
        from_user({"kind": "open_relation", "subject": CUSTOMER, "relation": "deduplicates", "other": CUSTOMER}),
    ]
    fill(data_dir, [*shop(), *relations])

    entities = exported_entities(call_tool, tmp_path / "atlas.zip")

    exported = entities_of_type(entities, "dataatlas_open_relation")
    held = sorted(
        (entity.attributes["subject_key"], entity.attributes["kind"], entity.attributes["other_key"])
        for entity in exported
    )
    assert held == sorted(
        [(COPY, "copies", CUSTOMER), (COPY, "replaces", CUSTOMER), (CUSTOMER, "deduplicates", CUSTOMER)]
    )
    assert all(
        "dataatlas_open_relation_subject" in text_of(entity) and "dataatlas_open_relation_other" in text_of(entity)
        for entity in exported
    )


def test_an_open_relation_with_an_end_not_in_force_names_the_missing_end(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop, an open element whose only declaration a person rejected, and an open relation to it.
    Act: export it.
    Assert: the list beside the archive names the missing end of the open relation.
    """
    element = from_user({"kind": "open_element", "ref": PRODUCT})
    relation = from_user({"kind": "open_relation", "subject": CUSTOMER, "relation": "feeds", "other": PRODUCT})
    rejection = Rejected(
        outcome="rejected",
        claim=element.id,
        producer=Person(kind="person", name="ann"),
        recorded=moment(1),
        reason=Reason.not_stated,
    )
    fill(data_dir, [*shop(), element, relation], [rejection])

    call_tool("atlas_export", {"path": str(tmp_path / "atlas.zip")})

    listed = [json.loads(line) for line in (tmp_path / "atlas.zip.not-exported.jsonl").read_text().splitlines()]
    assert {
        "claim": relation.id,
        "kind": "open_relation",
        "missing": [PRODUCT],
        "reason": "container not in force",
    } in listed


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(
            {"kind": "open_relation", "subject": CUSTOMER, "relation": "deduplicates", "other": CUSTOMER},
            id="a relation to itself",
        ),
        pytest.param(
            {"kind": "open_field", "element": "classification:pii", "field_name": "steward", "value": "legal"},
            id="a field value of a classification",
        ),
        pytest.param(
            {"kind": "open_relation", "subject": CUSTOMER, "relation": "labelled", "other": "classification:pii"},
            id="a relation to a classification",
        ),
    ],
)
def test_an_open_statement_of_one_thing_or_of_a_classification_is_stored(
    tmp_path: Path, call_tool: ToolCaller, payload: Payload
) -> None:
    """
    Arrange: a project with the system shop, its customer dataset and the classification pii.
    Act: declare an open relation from a dataset to itself, or an open statement about the classification.
    Assert: the tool records it, beside the declarations and the namespace on the path of the dataset.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    statements: list[Payload] = [
        {"kind": "system", "ref": system("shop")},
        {"kind": "dataset", "ref": "dataset:shop/crm/customer"},
        {"kind": "classification", "ref": "classification:pii", "name": "PII", "description": "Personal data."},
    ]
    shop_payload = {
        key: value.replace(CUSTOMER, "dataset:shop/crm/customer") if isinstance(value, str) else value
        for key, value in payload.items()
    }

    declared = call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [*statements, shop_payload],
            "origin": "user",
            "content": "The customer table holds personal data.",
            "agent": "claude",
            "model": "opus",
        },
    )

    assert declared == "Recorded 5 claims."


def test_an_open_form_of_a_classification_is_an_entity_without_a_link_to_it(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with a classification, an open field value of it and an open relation from a dataset to it.
    Act: export it.
    Assert: the archive passes validation; each open form is an entity that carries the classification key, linked
    to the dataset and not to the classification.
    """
    classification = from_user(
        {"kind": "classification", "ref": "classification:pii", "name": "PII", "description": "Personal data."}
    )
    value = from_user(
        {"kind": "open_field", "element": "classification:pii", "field_name": "steward", "value": "legal"}
    )
    relation = from_user(
        {"kind": "open_relation", "subject": CUSTOMER, "relation": "labelled", "other": "classification:pii"}
    )
    fill(data_dir, [*shop(), classification, value, relation])

    entities = exported_entities(call_tool, tmp_path / "atlas.zip")

    (field_value,) = entities_of_type(entities, "dataatlas_open_field_value")
    (open_relation,) = entities_of_type(entities, "dataatlas_open_relation")
    assert field_value.attributes["element_key"] == "classification:pii"
    assert "dataatlas_open_field_value_element" not in text_of(field_value)
    assert open_relation.attributes["other_key"] == "classification:pii"
    assert "dataatlas_open_relation_subject" in text_of(open_relation)
    assert "dataatlas_open_relation_other" not in text_of(open_relation)


def test_a_declaration_refuses_only_the_statements_that_name_an_undeclared_element(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a project without the system crm.
    Act: declare a dataset of crm, an open field value of that dataset, an open element with an open field value,
    and an open field value of an element that no statement declares, in one call.
    Assert: the open element and its value are recorded; the dataset, the value that depends on it and the value of
    the undeclared element are refused, each with its reason.
    """
    base = {"project": locate_project(call_tool, tmp_path)}

    declared = refusal(
        call_tool,
        "atlas_declare",
        {
            **base,
            "statements": [
                {"kind": "dataset", "ref": CUSTOMER},
                {"kind": "open_field", "element": CUSTOMER, "field_name": "refresh", "value": "daily"},
                {"kind": "open_element", "ref": PRODUCT},
                {"kind": "open_field", "element": PRODUCT, "field_name": "owner team", "value": "growth"},
                {"kind": "open_field", "element": "report:monthly_sales", "field_name": "owner", "value": "finance"},
            ],
            "origin": "user",
            "content": "Customer 360 belongs to the growth team.",
            "agent": "claude",
            "model": "opus",
        },
    )
    things = call_tool("atlas_query", {"sql": "select key from thing order by 1"})

    lines = declared.splitlines()
    assert lines[0].startswith("Recorded 2 claims and refused the statements below.")
    assert "- statements.0: system:crm is not declared: add its declaration to the statements" in lines
    assert "- statements.1: dataset:crm/public/customer is declared only by the refused statements.0" in lines
    assert "- statements.4: report:monthly_sales is not declared: add its declaration to the statements" in lines
    assert PRODUCT in things.splitlines()


def test_an_open_element_keeps_its_name_as_written(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a project.
    Act: declare an open element with the key written in plain words, look it up and export the store.
    Assert: the key holds the one form of the name, and the lookup and the entity name show the name as written.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    declared = call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [{"kind": "open_element", "ref": "Data Product:Customer 360"}],
            "origin": "user",
            "content": "A data product of the growth team.",
            "agent": "claude",
            "model": "opus",
        },
    )

    about = call_tool("atlas_about", {"key": PRODUCT})
    entities = exported_entities(call_tool, tmp_path / "atlas.zip")

    assert declared == "Recorded 1 claims."
    assert "Customer 360" in about
    assert entities[PRODUCT].attributes["name"] == "Customer 360"


def declare_with(call_tool: ToolCaller, base: dict[str, object], statements: list[Payload]) -> str:
    return call_tool(
        "atlas_declare",
        {
            **base,
            "statements": statements,
            "origin": "user",
            "content": "The table tbl of the system sys.",
            "agent": "claude",
            "model": "opus",
        },
    )


def test_an_open_kind_close_to_a_known_kind_is_stored_with_a_note(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a project.
    Act: declare an open element whose kind name is a misspelling of dataset.
    Assert: the claim is recorded under the key as written, and the result notes the known kind dataset.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}

    declared = declare_with(call_tool, base, [{"kind": "open_element", "ref": "datset:sys/tbl"}])
    things = call_tool("atlas_query", {"sql": "select key from thing order by 1"})

    lines = declared.splitlines()
    assert lines[0] == "Recorded 1 claims."
    assert "the kind datset is close to the known kind dataset" in lines[1]
    assert "datset:sys%2Ftbl" in things.splitlines()


def test_an_undeclared_element_of_a_kind_close_to_a_known_kind_is_named_in_the_problem(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a project with the system shop.
    Act: declare the system and an open field value of an undeclared element whose kind name is a misspelling of
    dataset.
    Assert: the problem of the field value names the known kind dataset.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}

    declared = refusal(
        call_tool,
        "atlas_declare",
        {
            **base,
            "statements": [
                {"kind": "system", "ref": system("shop")},
                {"kind": "open_field", "element": "datset:shop/tbl", "field_name": "refresh", "value": "daily"},
            ],
            "origin": "user",
            "content": "The table tbl refreshes daily.",
            "agent": "claude",
            "model": "opus",
        },
    )

    assert (
        "- statements.1: datset:shop%2Ftbl is not declared: add its declaration to the statements; the kind datset is "
        "close to the known kind dataset, whose key form is dataset:<system>/<name>/..."
    ) in declared.splitlines()


def test_a_finding_of_an_open_kind_close_to_a_known_kind_is_accepted_with_a_note(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a claimed extract task of the shop.
    Act: submit an open element whose kind name is a misspelling of rule.
    Assert: the finding is accepted, and the result notes the known kind rule.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    planned_shop(call_tool, base, tmp_path)
    task_id = task_id_of(claimed_extract(call_tool, base))

    accepted = call_tool(
        "atlas_submit_findings",
        {
            **base,
            "task_id": task_id,
            "findings": [found({"kind": "open_element", "ref": "rules:not deleted"}, 3, "where deleted_at is null")],
        },
    )

    lines = accepted.splitlines()
    assert lines[0] == "Accepted 1 claims. Task done."
    assert "the kind rules is close to the known kind rule" in lines[1]


def test_a_claimed_task_lists_the_most_used_open_names_with_counts_and_a_bound(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a planned extract task, and three open elements of one kind, each with a value of one shared field,
    and twelve other fields of one of them: fourteen open names.
    Act: claim the task.
    Assert: the result lists the open names with their counts, most used first, up to the bound of ten, then one line
    with the count left out and the report that lists them all.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    planned_shop(call_tool, base, tmp_path)
    elements = ["data_product:a", "data_product:b", "data_product:c"]
    declare_with(
        call_tool,
        base,
        [
            *({"kind": "open_element", "ref": element} for element in elements),
            *(
                {"kind": "open_field", "element": element, "field_name": "owner team", "value": "x"}
                for element in elements
            ),
            *(
                {"kind": "open_field", "element": "data_product:a", "field_name": f"f{number:02}", "value": "x"}
                for number in range(1, 13)
            ),
        ],
    )

    lines = claimed_extract(call_tool, base).splitlines()

    at = lines.index("open names held, most used first:")
    assert lines[at + 1 : at + 12] == [
        "  element kind data_product: 3 claims in force",
        "  field owner_team: 3 claims in force",
        *(f"  field f{number:02}: 1 claims in force" for number in range(1, 9)),
        "  4 more open names: atlas_export_gaps lists them all",
    ]
