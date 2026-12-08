import json
import zipfile
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import insert

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.base import OtherName
from agent_skills_mcp.atlas.claims import State
from agent_skills_mcp.atlas.sources import SourceKind, SourceKindName
from agent_skills_mcp.atlas.statements import (
    Cause,
    CauseName,
    ConceptRelationKind,
    ConceptRelationName,
    SystemKind,
    SystemKindName,
    Transformation,
    TransformationName,
)
from tests.atlas_db import Atlases, build_test_project, fill, locate_project, whole_documents
from tests.atlas_payloads import Payload, concept, dataset, field, system
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import shop_rows, task_id_of
from tests.test_atlas_export import shop


@pytest.mark.parametrize(
    ("open_list", "known", "member"),
    [
        pytest.param(TypeAdapter[object](TransformationName), "identity", Transformation.identity, id="transformation"),
        pytest.param(
            TypeAdapter[object](ConceptRelationName),
            "narrower_than",
            ConceptRelationKind.parent_concept,
            id="concept relation",
        ),
        pytest.param(TypeAdapter[object](SystemKindName), "file_store", SystemKind.file_store, id="system kind"),
        pytest.param(TypeAdapter[object](CauseName), "not_parsed", Cause.not_parsed, id="cause"),
        pytest.param(TypeAdapter[object](SourceKindName), "transcript", SourceKind.transcript, id="source kind"),
    ],
)
def test_an_open_list_parses_a_known_name_to_its_member_and_any_other_name_as_written(
    open_list: TypeAdapter[object], known: str, member: object
) -> None:
    """
    Arrange: an open list, one of its known names and a name that it does not know.
    Act: parse both names.
    Assert: the known name is its member, with the behaviour of that member, and the other name is kept as written.
    """
    parsed = (open_list.validate_python(known), open_list.validate_python("data_lake-2"))

    assert parsed == (member, OtherName("data_lake-2"))


def open_names_atlas(tmp_path: Path, call_tool: ToolCaller) -> dict[str, object]:
    """
    The shop with its catalog, a document source of the kind meeting_notes, and a statement with another name for
    each open list: the system kind data_lake and the concept relation depends_on through atlas_declare, and the
    transformation pivot and the gap cause vendor_api as findings of the view definition, and a description from
    the notes.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [
                {"kind": "system", "ref": system("shop")},
                {"kind": "system_kind", "subject": system("shop"), "system_kind": "data_lake"},
                {"kind": "concept", "ref": concept("order"), "definition": "A request to buy."},
                {"kind": "concept", "ref": concept("invoice"), "definition": "A request to pay."},
                {
                    "kind": "concept_relation",
                    "subject": concept("order"),
                    "relation": "depends_on",
                    "other": concept("invoice"),
                },
            ],
            "origin": "user",
            "content": "shop is a data lake, and an order depends on an invoice.",
            "agent": "claude",
            "model": "opus",
        },
    )
    rows = tmp_path / "shop.jsonl"
    rows.write_text(shop_rows(), encoding="utf-8")
    call_tool("atlas_import_catalog", {**base, "rows_file": str(rows)})
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "customer.txt").write_text("A customer is a person who buys.\n", encoding="utf-8")
    call_tool("atlas_track_documents", {**base, "path": str(notes), "kind": "meeting_notes"})
    call_tool("atlas_read_tracked", base)
    batches = [
        {"name": "notes" if item["document"] == "documents:notes/customer.txt" else "view", "slices": [item]}
        for item in whole_documents(call_tool("atlas_map", base))
    ]
    call_tool("atlas_plan", {**base, "batches": batches})
    findings: dict[str, list[Payload]] = {
        "view": [
            {
                "statement": {
                    "kind": "derivation",
                    "target": field("shop", "crm", "active_customer", "id"),
                    "source": field("shop", "crm", "customer", "id"),
                    "transformation": "pivot",
                },
                "first_line": 1,
                "last_line": 1,
                "quote": "select id",
            },
            {
                "statement": {
                    "kind": "gap",
                    "subject": dataset("shop", "crm", "active_customer"),
                    "missing": "access",
                    "cause": "vendor_api",
                },
                "first_line": 2,
                "last_line": 2,
                "quote": "from crm.customer",
            },
        ],
        "notes": [
            {
                "statement": {
                    "kind": "description",
                    "subject": dataset("shop", "crm", "customer"),
                    "text": "A person who buys.",
                },
                "first_line": 1,
                "last_line": 1,
                "quote": "A customer is a person who buys.",
            }
        ],
    }
    for batch, submitted in findings.items():
        claimed = call_tool(
            "atlas_claim_task", {**base, "kind": "extract", "batch": batch, "agent": "atlas-extractor", "model": "h"}
        )
        accepted = call_tool("atlas_submit_findings", {**base, "task_id": task_id_of(claimed), "findings": submitted})
        assert accepted == f"Accepted {len(submitted)} claims. Task done."
    return base


class ExportedEntity(BaseModel):
    """One entity of an exported archive, with its attributes, its custom attributes and every other part."""

    model_config = ConfigDict(extra="allow")

    attributes: dict[str, object]
    custom_attributes: dict[str, str] = Field(default_factory=dict[str, str], alias="customAttributes")


def exported_entities(call_tool: ToolCaller, archive: Path) -> dict[str, ExportedEntity]:
    """Export the atlas and read each entity of the archive, by qualified name."""
    result = call_tool("atlas_export", {"path": str(archive)})
    assert result.splitlines()[-1] == "validation: passed"
    entities: dict[str, ExportedEntity] = {}
    with zipfile.ZipFile(archive) as opened:
        for name in opened.namelist():
            match json.loads(opened.read(name)):
                case {"entity": {"attributes": {"qualifiedName": str(qualified_name)}} as entity}:
                    entities[qualified_name] = ExportedEntity.model_validate(entity)
                case _:
                    pass
    return entities


@pytest.mark.parametrize(
    ("table", "column", "written"),
    [
        pytest.param("system_kind", "system_kind", "data_lake", id="system kind"),
        pytest.param("concept_relation", "relation", "depends_on", id="concept relation"),
        pytest.param("derivation", "transformation", "pivot", id="transformation"),
        pytest.param("gap", "cause", "vendor_api", id="cause"),
        pytest.param("document", "kind", "meeting_notes", id="source kind"),
    ],
)
def test_another_name_of_an_open_list_is_accepted_and_stored_as_written(
    tmp_path: Path, call_tool: ToolCaller, table: str, column: str, written: str
) -> None:
    """
    Arrange: an atlas whose tools took a statement with another name for each open list.
    Act: select the column of the list from its table.
    Assert: the store holds the name as written.
    """
    open_names_atlas(tmp_path, call_tool)

    selected = call_tool("atlas_query", {"sql": f"select distinct {column} from {table} order by 1"})

    assert written in selected.splitlines()


@pytest.mark.parametrize(
    ("key", "shown"),
    [
        pytest.param("system:shop", "system:shop is a data_lake", id="system kind"),
        pytest.param("concept:order", "concept:order depends_on concept:invoice", id="concept relation"),
        pytest.param(
            "field:shop/crm/active_customer/id",
            "field:shop/crm/active_customer/id <- field:shop/crm/customer/id (pivot)",
            id="transformation",
        ),
        pytest.param(
            "dataset:shop/crm/active_customer",
            "dataset:shop/crm/active_customer has no known access (vendor_api)",
            id="cause",
        ),
        pytest.param("dataset:shop/crm/customer", "(meeting_notes)", id="source kind"),
    ],
)
def test_the_lookup_shows_another_name_of_an_open_list(
    tmp_path: Path, call_tool: ToolCaller, key: str, shown: str
) -> None:
    """
    Arrange: an atlas whose tools took a statement with another name for each open list.
    Act: look up the thing of each statement.
    Assert: the lookup shows the name as written.
    """
    open_names_atlas(tmp_path, call_tool)

    about = call_tool("atlas_about", {"key": key})

    assert shown in about


def test_the_export_writes_another_name_of_an_open_list_in_its_generic_form(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an atlas whose tools took a statement with another name for each open list.
    Act: export it.
    Assert: the archive passes validation; the system kind, the transformation and the cause are custom attributes
    beside empty enum attributes, the concept relation is the generic term relation with its kind, and the source
    keeps its kind as written.
    """
    open_names_atlas(tmp_path, call_tool)

    entities = exported_entities(call_tool, tmp_path / "atlas.zip")

    system_entity = entities["system:shop"]
    derivation = entities["derivation:field:shop/crm/active_customer/id<-field:shop/crm/customer/id"]
    gap = entities["gap:dataset:shop/crm/active_customer#access/vendor_api"]
    order = entities["concept:order"].model_dump_json(by_alias=True)
    invoice = entities["concept:invoice"].model_dump_json(by_alias=True)
    assert (system_entity.custom_attributes, "kind" in system_entity.attributes) == (
        {"kind": "data_lake", "state": "unverified"},
        False,
    )
    assert (derivation.custom_attributes, "transformation" in derivation.attributes) == (
        {"known_process": "false", "state": "unverified", "transformation": "pivot"},
        False,
    )
    assert (gap.custom_attributes, "cause" in gap.attributes) == (
        {"cause": "vendor_api", "state": "unverified"},
        False,
    )
    assert '"dataatlas_term_relation"' in order + invoice
    assert '"kind":"depends_on"' in order + invoice
    assert entities["source:documents:notes/customer.txt"].attributes["kind"] == "meeting_notes"


def test_a_field_that_an_entity_holds_as_a_custom_attribute_is_not_lacking(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an atlas whose system has another kind.
    Act: ask for the gap report.
    Assert: the report counts the product and the owner of the system as lacking, and not its kind.
    """
    open_names_atlas(tmp_path, call_tool)

    report = call_tool("atlas_export_gaps", {})

    assert "  dataatlas_system product: 1 of 1" in report
    assert "dataatlas_system kind" not in report


def unrecognized_record() -> dict[str, object]:
    return {
        "id": "c-00000000000000ff",
        "statement": {"kind": "retention", "subject": "dataset:crm/public/customer", "days": 30},
        "evidence": {"kind": "report", "origin": "user", "content": "Customers are kept 30 days."},
        "producer": {"kind": "script", "name": "newer"},
        "recorded": "2026-01-01T00:00:00Z",
    }


def store_with_an_unrecognized_claim(data_dir: Path) -> None:
    """The shop, and a claim of a statement kind that this code does not know, written into the database."""
    fill(data_dir, shop())
    record = unrecognized_record()
    with Atlases() as atlases, atlases.open(data_dir).writer.begin() as connection:
        connection.execute(
            insert(orm.Claim).values(
                id=record["id"],
                project=build_test_project().id,
                kind="retention",
                state=State.unverified,
                producer_kind="script",
                producer_name="newer",
                evidence_kind="report",
                recorded="2026-01-01T00:00:00+00:00",
                record=json.dumps(record),
            )
        )
        connection.execute(insert(orm.Mention).values(claim=record["id"], key="dataset:crm/public/customer"))


def test_a_lookup_shows_a_claim_that_this_version_does_not_recognize(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a store that holds a claim of a statement kind that this code does not know.
    Act: look up the thing that it mentions, and search for it.
    Assert: the lookup shows the other claims and the unrecognized claim with its kind and stored record; the
    search answers.
    """
    store_with_an_unrecognized_claim(data_dir)

    about = call_tool("atlas_about", {"key": "dataset:crm/public/customer"})
    found = call_tool("atlas_find", {"text": "customer"})

    assert "not recognized by this version:" in about
    assert f"  retention | c-00000000000000ff unverified: {json.dumps(unrecognized_record())}" in about
    assert "dataset:crm/public/customer" in found


def test_the_export_lists_a_claim_that_this_version_does_not_recognize(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a store that holds a claim of a statement kind that this code does not know.
    Act: export it and ask for the gap report.
    Assert: the export passes validation and lists the claim as not exported with the reason unrecognized, its kind
    and its stored record; the gap report lists it.
    """
    store_with_an_unrecognized_claim(data_dir)
    archive = tmp_path / "atlas.zip"

    result = call_tool("atlas_export", {"path": str(archive)})
    report = call_tool("atlas_export_gaps", {})

    listed = [json.loads(line) for line in (tmp_path / "atlas.zip.not-exported.jsonl").read_text().splitlines()]
    assert result.splitlines()[-1] == "validation: passed"
    assert listed == [
        {
            "claim": "c-00000000000000ff",
            "kind": "retention",
            "reason": "unrecognized",
            "record": json.dumps(unrecognized_record()),
        }
    ]
    assert "claims that this version does not recognize:\n  c-00000000000000ff retention: " in report
