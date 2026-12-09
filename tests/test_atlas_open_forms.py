from pathlib import Path

import pytest
from pydantic import TypeAdapter

from agent_skills_mcp.atlas.refs import AnyRef, OpenRef, Ref, key_of
from agent_skills_mcp.atlas.statements import AnyStatement, OpenFieldValue, OpenRelation, Statement
from tests.atlas_db import fill, locate_project, whole_documents
from tests.atlas_payloads import Payload, system
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import refusal, shop_rows, task_id_of
from tests.test_atlas_export import from_user, read_in, shop
from tests.test_atlas_open_lists import exported_entities

PRODUCT = "data_product:customer_360"
REPORT = "report:monthly_sales"
CUSTOMER = "dataset:shop/crm/customer"
ACTIVE = "dataset:shop/crm/active_customer"


def declared_statements() -> list[Payload]:
    """
    Two open elements of two kind names, written in plain words, an open field value of each kind of element, and
    open relations between a known and an open element and between two open elements.
    """
    return [
        {"kind": "open_element", "ref": "Data Product:Customer 360"},
        {"kind": "open_element", "ref": "report:monthly sales"},
        {"kind": "name", "subject": PRODUCT, "name": "Customer 360"},
        {"kind": "open_field", "element": CUSTOMER, "field_name": "Refresh Schedule", "value": "daily"},
        {"kind": "open_field", "element": PRODUCT, "field_name": "owner team", "value": "growth"},
        {"kind": "open_relation", "subject": CUSTOMER, "relation": "feeds", "other": PRODUCT},
        {
            "kind": "open_relation",
            "subject": PRODUCT,
            "relation": "Published In",
            "other": REPORT,
            "description": "The product is a page of the report.",
        },
    ]


def declare(call_tool: ToolCaller, base: dict[str, object], statements: list[Payload]) -> str:
    return call_tool(
        "atlas_declare",
        {
            **base,
            "statements": statements,
            "origin": "user",
            "content": "The customer table feeds Customer 360, a page of the monthly sales report.",
            "agent": "claude",
            "model": "opus",
        },
    )


def planned_shop(call_tool: ToolCaller, base: dict[str, object], tmp_path: Path) -> None:
    """Declare the system shop, import its catalog and plan its view definition as the extract batch all."""
    declare(call_tool, base, [{"kind": "system", "ref": system("shop")}])
    rows = tmp_path / "shop.jsonl"
    rows.write_text(shop_rows(), encoding="utf-8")
    call_tool("atlas_import_catalog", {**base, "rows_file": str(rows)})
    call_tool(
        "atlas_plan", {**base, "batches": [{"name": "all", "slices": whole_documents(call_tool("atlas_map", base))}]}
    )


def claimed_extract(call_tool: ToolCaller, base: dict[str, object]) -> str:
    return call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "h"}
    )


def found(statement: Payload, line: int, quote: str) -> Payload:
    return {"statement": statement, "first_line": line, "last_line": line, "quote": quote}


def open_forms_atlas(tmp_path: Path, call_tool: ToolCaller) -> dict[str, object]:
    """
    The shop with its catalog, the declared open forms, and findings of the view definition: an open element of a
    third kind name, an open field value of a known element and an open relation from a known to an open element.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    planned_shop(call_tool, base, tmp_path)
    declare(call_tool, base, declared_statements())
    task_id = task_id_of(claimed_extract(call_tool, base))
    findings = [
        found({"kind": "open_element", "ref": "filter rule:not deleted"}, 3, "where deleted_at is null"),
        found(
            {"kind": "open_field", "element": ACTIVE, "field_name": "row filter", "value": "deleted_at is null"},
            3,
            "where deleted_at is null",
        ),
        found(
            {"kind": "open_relation", "subject": ACTIVE, "relation": "applies", "other": "filter_rule:not_deleted"},
            3,
            "where deleted_at is null",
        ),
    ]
    accepted = call_tool("atlas_submit_findings", {**base, "task_id": task_id, "findings": findings})
    assert accepted == "Accepted 3 new claims and 0 findings that the atlas held already. Task done."
    return base


@pytest.mark.parametrize(
    ("written", "form"),
    [
        pytest.param("Data Product:Customer 360", "data_product:customer_360", id="words"),
        pytest.param("DATA-PRODUCT:Customer_360", "data_product:customer_360", id="capitals and joiners"),
        pytest.param("データ製品:顧客 一覧", "データ製品:顧客_一覧", id="another script"),
        pytest.param("data product:eu/2026", "data_product:eu%2F2026", id="a separator in the name"),
    ],
)
def test_an_open_key_puts_the_kind_name_and_the_name_in_one_form(written: str, form: str) -> None:
    """
    Arrange: an open element key in one spelling.
    Act: parse it as a reference.
    Assert: it is an open element whose key holds the kind name and the name in their one form.
    """
    parsed = TypeAdapter[AnyRef](Ref).validate_python(written)

    assert (isinstance(parsed, OpenRef), key_of(parsed)) == (True, form)


@pytest.mark.parametrize(
    ("payload", "written", "form"),
    [
        pytest.param(
            {"kind": "open_field", "element": PRODUCT, "value": "growth"}, "Owner Team", "owner_team", id="field"
        ),
        pytest.param(
            {"kind": "open_relation", "subject": PRODUCT, "other": REPORT},
            "Published-In",
            "published_in",
            id="relation",
        ),
        pytest.param(
            {"kind": "open_field", "element": PRODUCT, "value": "x"}, "担当 チーム", "担当_チーム", id="script"
        ),
    ],
)
def test_an_open_field_name_and_relation_kind_are_put_in_one_form(payload: Payload, written: str, form: str) -> None:
    """
    Arrange: an open field value or an open relation with a name in plain words, mixed case or another script.
    Act: parse the statement.
    Assert: the name is in its one form.
    """
    name = "field_name" if payload["kind"] == "open_field" else "relation"

    parsed = TypeAdapter[AnyStatement](Statement).validate_python({**payload, name: written})

    match parsed:
        case OpenFieldValue(field_name=held) | OpenRelation(relation=held):
            assert held == form
        case _:
            pytest.fail(f"expected an open statement, got {parsed.kind}")


@pytest.mark.parametrize(
    ("key", "problem"),
    [
        pytest.param(
            "Dataset:x", "must be dataset:<system>/<name>/...: the kind is written in lower case", id="a known kind"
        ),
        pytest.param(
            "System:shop", "must be system:<system>: the kind is written in lower case", id="another known kind"
        ),
        pytest.param("data product: ", "name must hold a character that is not blank", id="a blank name"),
        pytest.param(" - :x", "element_kind must hold a character that is not blank", id="a blank kind name"),
    ],
)
def test_an_open_key_with_a_known_kind_or_a_blank_name_is_refused(key: str, problem: str) -> None:
    """
    Arrange: an open element key whose kind name is the form of a known kind, or whose name is blank.
    Act: parse it as a reference.
    Assert: it is refused, and a known kind is named with its key form.
    """
    with pytest.raises(ValueError, match=problem):
        TypeAdapter[AnyRef](Ref).validate_python(key)


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        pytest.param("thing", "key", PRODUCT, id="first kind name"),
        pytest.param("thing", "key", REPORT, id="second kind name"),
        pytest.param("thing", "key", "filter_rule:not_deleted", id="kind name of a finding"),
        pytest.param("open_field", "field", "refresh_schedule", id="field of a known element"),
        pytest.param("open_field", "field", "owner_team", id="field of an open element"),
        pytest.param("open_field", "field", "row_filter", id="field of a finding"),
        pytest.param("open_relation", "relation", "feeds", id="relation"),
        pytest.param("open_relation", "relation", "applies", id="relation of a finding"),
    ],
)
def test_each_open_form_is_accepted_and_stored(
    tmp_path: Path, call_tool: ToolCaller, table: str, column: str, value: str
) -> None:
    """
    Arrange: an atlas that took open forms through atlas_declare and atlas_submit_findings.
    Act: select the names of one table.
    Assert: the store holds each name in its one form.
    """
    open_forms_atlas(tmp_path, call_tool)

    selected = call_tool("atlas_query", {"sql": f"select distinct {column} from {table} order by 1"})

    assert value in selected.splitlines()


@pytest.mark.parametrize(
    ("key", "shown"),
    [
        pytest.param(PRODUCT, f"declared {PRODUCT}", id="open element"),
        pytest.param(PRODUCT, "Customer 360", id="name of an open element"),
        pytest.param(PRODUCT, f"{PRODUCT} owner_team: growth", id="field of an open element"),
        pytest.param(CUSTOMER, f"{CUSTOMER} refresh_schedule: daily", id="field of a known element"),
        pytest.param(CUSTOMER, f"{CUSTOMER} feeds {PRODUCT}", id="relation from a known element"),
        pytest.param(PRODUCT, f"{CUSTOMER} feeds {PRODUCT}", id="relation to an open element"),
        pytest.param(
            REPORT, f"{PRODUCT} published_in {REPORT}: The product is a page of the report.", id="relation of two"
        ),
        pytest.param(ACTIVE, f"{ACTIVE} row_filter: deleted_at is null", id="field of a finding"),
        pytest.param("Filter Rule:Not Deleted", f"{ACTIVE} applies filter_rule:not_deleted", id="key in words"),
    ],
)
def test_the_lookup_shows_each_open_form(tmp_path: Path, call_tool: ToolCaller, key: str, shown: str) -> None:
    """
    Arrange: an atlas that took open forms through atlas_declare and atlas_submit_findings.
    Act: look up a known or an open element.
    Assert: the lookup shows the open statement.
    """
    open_forms_atlas(tmp_path, call_tool)

    about = call_tool("atlas_about", {"key": key})

    assert shown in about


def test_the_lookup_shows_the_support_of_an_open_statement(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas that took an open field value as a finding with a quote.
    Act: look up its element.
    Assert: the line of the open field value cites the lines and the quote it was read from.
    """
    open_forms_atlas(tmp_path, call_tool)

    about = call_tool("atlas_about", {"key": ACTIVE})

    lines = about.splitlines()
    at = next(index for index, line in enumerate(lines) if "row_filter: deleted_at is null" in line)
    assert '.sql#L3-L3 (catalog) "where deleted_at is null"' in "\n".join(lines[at : at + 3])


@pytest.mark.parametrize(
    ("text", "kind", "key"),
    [
        pytest.param("customer 360", None, PRODUCT, id="by name"),
        pytest.param("monthly sales", None, REPORT, id="by key"),
        pytest.param("data product", None, PRODUCT, id="by kind name"),
        pytest.param("customer", "Data Product", PRODUCT, id="filtered by kind name"),
    ],
)
def test_find_reaches_an_open_element(
    tmp_path: Path, call_tool: ToolCaller, text: str, kind: str | None, key: str
) -> None:
    """
    Arrange: an atlas with open elements of two kind names.
    Act: find by a name, by words of the key, by the kind name, or with the kind name as the filter.
    Assert: the open element is found.
    """
    open_forms_atlas(tmp_path, call_tool)

    found_text = call_tool("atlas_find", {"text": text} if kind is None else {"text": text, "kind": kind})

    assert key in found_text


def test_the_filter_by_kind_name_leaves_out_other_kinds(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas with a dataset and an open element that share the word customer.
    Act: find customer with the kind name as the filter.
    Assert: the open element is found and the dataset is not.
    """
    open_forms_atlas(tmp_path, call_tool)

    found_text = call_tool("atlas_find", {"text": "customer", "kind": "data_product"})

    assert (PRODUCT in found_text, CUSTOMER in found_text) == (True, False)


def test_the_export_holds_each_open_form_and_passes_validation(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas that took open forms through atlas_declare and atlas_submit_findings.
    Act: export it, which validates the archive.
    Assert: the archive passes validation; an open element is the open element entity with its kind name and its
    name, and no other names, an open field value is an open field value entity linked to its element, and an open relation is an open
    relation entity with its kind name and description, linked to both ends.
    """
    open_forms_atlas(tmp_path, call_tool)

    entities = exported_entities(call_tool, tmp_path / "atlas.zip")

    product = entities[PRODUCT]
    product_text = product.model_dump_json(by_alias=True)
    assert '"typeName":"dataatlas_open_element"' in product_text
    assert (product.attributes["kind"], product.attributes["name"]) == ("data_product", "Customer 360")
    assert "names" not in product.custom_attributes
    assert entities[f"open_field:{CUSTOMER}#refresh_schedule"].attributes["value"] == "daily"
    assert entities[f"open_field:{PRODUCT}#owner_team"].attributes["value"] == "growth"
    assert entities[f"open_field:{ACTIVE}#row_filter"].attributes["value"] == "deleted_at is null"
    feeds = entities[f"open_relation:{CUSTOMER}#feeds@{PRODUCT}"]
    published = entities[f"open_relation:{PRODUCT}#published_in@{REPORT}"]
    assert feeds.attributes["kind"] == "feeds"
    assert '"dataatlas_open_relation_other"' in feeds.model_dump_json(by_alias=True)
    assert published.attributes["description"] == "The product is a page of the report."


def test_two_kind_names_share_one_entity_type(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas with open elements of the kind names data product, report and filter rule.
    Act: export it.
    Assert: each is an entity of the one open element type, which carries its kind name.
    """
    open_forms_atlas(tmp_path, call_tool)

    entities = exported_entities(call_tool, tmp_path / "atlas.zip")

    kinds = {
        key: (entities[key].model_dump(by_alias=True)["typeName"], entities[key].attributes["kind"])
        for key in (PRODUCT, REPORT, "filter_rule:not_deleted")
    }
    assert kinds == {
        PRODUCT: ("dataatlas_open_element", "data_product"),
        REPORT: ("dataatlas_open_element", "report"),
        "filter_rule:not_deleted": ("dataatlas_open_element", "filter_rule"),
    }


def test_a_conflict_of_one_open_field_takes_the_single_value_choice_in_lookup_and_export(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an atlas with the shop, a value of an open field of a dataset in the user's words, and an earlier
    value of the same field in code.
    Act: look up the dataset and export the same store.
    Assert: the lookup lists the user's value first, the export writes the user's value, and the list beside the
    archive names the value in code as a conflict that the person step decided.
    """
    subject = "dataset:crm/public/customer"
    in_code = read_in(
        {"kind": "open_field", "element": subject, "field_name": "refresh schedule", "value": "hourly"},
        "etl/copy.py",
        minutes=-5,
    )
    by_user = from_user({"kind": "open_field", "element": subject, "field_name": "refresh schedule", "value": "daily"})
    fill(data_dir, [*shop(), in_code, by_user])

    about = call_tool("atlas_about", {"key": subject})
    entities = exported_entities(call_tool, tmp_path / "atlas.zip")

    daily = about.index("refresh_schedule: daily")
    hourly = about.index("refresh_schedule: hourly")
    listed = (tmp_path / "atlas.zip.not-exported.jsonl").read_text()
    assert daily < hourly
    assert entities[f"open_field:{subject}#refresh_schedule"].attributes["value"] == "daily"
    assert f'"claim": "{in_code.id}"' in listed
    assert f'"selected": "{by_user.id}"' in listed
    assert '"step": "person"' in listed


def test_a_submission_with_one_refused_open_form_writes_the_other_statements(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a claimed extract task.
    Act: submit an open element, an open field value and an open element whose kind name is a known kind.
    Assert: the tool names the refused finding, and the store holds the other two statements.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    planned_shop(call_tool, base, tmp_path)
    task_id = task_id_of(claimed_extract(call_tool, base))
    findings = [
        found({"kind": "open_element", "ref": "filter rule:not deleted"}, 3, "where deleted_at is null"),
        found({"kind": "open_element", "ref": "Field:not deleted"}, 3, "where deleted_at is null"),
        found(
            {"kind": "open_field", "element": ACTIVE, "field_name": "row filter", "value": "deleted_at is null"},
            3,
            "where deleted_at is null",
        ),
    ]

    refused = refusal(call_tool, "atlas_submit_findings", {**base, "task_id": task_id, "findings": findings})
    things = call_tool(
        "atlas_query", {"sql": "select key from thing where kind = :kind", "parameters": {"kind": "open_element"}}
    )
    values = call_tool("atlas_query", {"sql": "select field from open_field"})

    assert refused.startswith("Accepted 2 findings, of which the atlas held 0 already, and refused the findings below.")
    assert "must be field:<system>/<dataset names>/<field>: the kind is written in lower case" in refused
    assert "filter_rule:not_deleted" in things.splitlines()
    assert "row_filter" in values.splitlines()


def test_a_declaration_with_one_refused_open_form_records_the_others(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a project.
    Act: declare an open element, an open element with a blank name and an open relation, in one call.
    Assert: the tool records the two statements that parse and lists the problem of the blank name.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}

    declared = refusal(
        call_tool,
        "atlas_declare",
        {
            **base,
            "statements": [
                {"kind": "open_element", "ref": "data product:customer 360"},
                {"kind": "open_element", "ref": "data product: "},
                {"kind": "open_element", "ref": "report:monthly sales"},
            ],
            "origin": "user",
            "content": "Customer 360 is a page of the monthly sales report.",
            "agent": "claude",
            "model": "opus",
        },
    )
    things = call_tool("atlas_query", {"sql": "select key from thing order by 1"})

    assert declared.splitlines()[0].startswith("Recorded 2 claims and refused the statements below.")
    assert "name must hold a character that is not blank" in declared
    assert {PRODUCT, REPORT} <= set(things.splitlines())


def test_the_gap_report_lists_each_open_name_with_its_count(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas that took open forms through atlas_declare and atlas_submit_findings.
    Act: read the gap report.
    Assert: it lists each open element kind, relation kind and field name with its count of claims in force.
    """
    open_forms_atlas(tmp_path, call_tool)

    report = call_tool("atlas_export_gaps", {})

    lines = report.splitlines()
    at = lines.index("open names, where the known model has no type:")
    assert lines[at + 1 : at + 10] == [
        "  element kind data_product: 1 claims in force",
        "  element kind filter_rule: 1 claims in force",
        "  element kind report: 1 claims in force",
        "  field owner_team: 1 claims in force",
        "  field refresh_schedule: 1 claims in force",
        "  field row_filter: 1 claims in force",
        "  relation kind applies: 1 claims in force",
        "  relation kind feeds: 1 claims in force",
        "  relation kind published_in: 1 claims in force",
    ]


def test_a_claimed_task_lists_the_open_names_the_store_holds(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas whose user declared open forms, and a planned extract task.
    Act: claim the task.
    Assert: the result lists the open element kinds, relation kinds and field names the store holds, for reuse.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    planned_shop(call_tool, base, tmp_path)
    declare(call_tool, base, declared_statements())

    claimed = claimed_extract(call_tool, base)

    lines = claimed.splitlines()
    at = lines.index("open names held, most used first:")
    assert lines[at + 1 :] == [
        "  element kind data_product: 1 claims in force",
        "  element kind report: 1 claims in force",
        "  field owner_team: 1 claims in force",
        "  field refresh_schedule: 1 claims in force",
        "  relation kind feeds: 1 claims in force",
        "  relation kind published_in: 1 claims in force",
    ]


def test_an_open_element_takes_a_description_an_owner_and_a_classification(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a project with an open element and a classification.
    Act: declare a description, an owner and a classification assignment of the open element, and look it up.
    Assert: the lookup shows each of them.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    declare(
        call_tool,
        base,
        [
            {"kind": "open_element", "ref": "data product:customer 360"},
            {"kind": "classification", "ref": "classification:pii", "name": "PII", "description": "Personal data."},
            {"kind": "description", "subject": PRODUCT, "text": "One view of each customer."},
            {"kind": "owner", "subject": PRODUCT, "text": "growth team"},
            {"kind": "classification_assignment", "classification": "classification:pii", "target": PRODUCT},
        ],
    )

    about = call_tool("atlas_about", {"key": PRODUCT})

    assert "One view of each customer." in about
    assert "growth team" in about
    assert "classification:pii" in about


def test_a_kind_name_with_a_separator_is_escaped_in_its_key() -> None:
    """
    Arrange: an open element whose kind name holds a slash and a colon, and whose name holds a colon.
    Act: write its key and parse the key again.
    Assert: the slash and the colon of the kind name are escaped in the key, and the key parses to the same element.
    """
    element = OpenRef.model_validate({"kind": "open", "element_kind": "data/pro:duct", "name": "a:b"})

    key = key_of(element)

    assert (key, TypeAdapter[AnyRef](Ref).validate_python(key)) == ("data%2Fpro%3Aduct:a:b", element)
