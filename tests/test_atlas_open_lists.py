import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import insert, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.base import BareName, OtherName
from agent_skills_mcp.atlas.claims import Claim, Report, Script, State
from agent_skills_mcp.atlas.refs import SystemRef
from agent_skills_mcp.atlas.render import counted
from agent_skills_mcp.atlas.sources import SourceKind, SourceKindName
from agent_skills_mcp.atlas.statements import (
    Cause,
    CauseName,
    ConceptRelationKind,
    ConceptRelationName,
    KindOfSystem,
    SystemKind,
    SystemKindName,
    Transformation,
    TransformationName,
)
from tests.atlas_db import Atlases, build_test_project, fill, locate_project, whole_documents
from tests.atlas_payloads import Payload, concept, dataset, field, system
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import refusal, shop_rows, task_id_of
from tests.test_atlas_export import from_user, shop

OPEN_LISTS = [
    pytest.param(TypeAdapter[object](TransformationName), id="transformation"),
    pytest.param(TypeAdapter[object](ConceptRelationName), id="concept relation"),
    pytest.param(TypeAdapter[object](SystemKindName), id="system kind"),
    pytest.param(TypeAdapter[object](CauseName), id="cause"),
    pytest.param(TypeAdapter[object](SourceKindName), id="source kind"),
]


@pytest.mark.parametrize("open_list", OPEN_LISTS)
@pytest.mark.parametrize(
    ("written", "form"),
    [
        pytest.param("Data Lake", "data_lake", id="words"),
        pytest.param("data-lake", "data_lake", id="hyphen"),
        pytest.param("DATA_LAKE", "data_lake", id="capitals"),
        pytest.param(" data \t- _lake ", "data_lake", id="runs of blanks and joiners"),
        pytest.param("データレイク", "データレイク", id="another script"),
    ],
)
def test_an_open_list_puts_another_name_in_one_form(open_list: TypeAdapter[object], written: str, form: str) -> None:
    """
    Arrange: an open list and a name that it does not know, in one spelling.
    Act: parse the name as an input.
    Assert: the name is another name in its one form.
    """
    parsed = open_list.validate_python(written)

    assert parsed == OtherName(form)


@pytest.mark.parametrize(
    ("open_list", "written", "member"),
    [
        pytest.param(TypeAdapter[object](TransformationName), "Identity", Transformation.identity, id="transformation"),
        pytest.param(
            TypeAdapter[object](ConceptRelationName),
            "Narrower Than",
            ConceptRelationKind.parent_concept,
            id="concept relation",
        ),
        pytest.param(
            TypeAdapter[object](SystemKindName),
            "relational-database",
            SystemKind.relational_database,
            id="system kind",
        ),
        pytest.param(TypeAdapter[object](CauseName), "Not_Parsed", Cause.not_parsed, id="cause"),
        pytest.param(TypeAdapter[object](SourceKindName), "TRANSCRIPT", SourceKind.transcript, id="source kind"),
    ],
)
def test_a_spelling_of_a_known_name_is_the_known_name(
    open_list: TypeAdapter[object], written: str, member: object
) -> None:
    """
    Arrange: an open list and a known name of it in another spelling.
    Act: parse it as an input.
    Assert: it is the known name, with the behaviour of that member.
    """
    parsed = open_list.validate_python(written)

    assert parsed == member


def test_a_store_holds_a_known_name_once_however_it_was_spelled(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a project.
    Act: declare the kind of two systems, one with the known name and one with a spelling of it in words.
    Assert: the store holds the known name alone.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [
                {"kind": "system", "ref": system("shop")},
                {"kind": "system", "ref": system("crm")},
                {"kind": "system_kind", "subject": system("shop"), "system_kind": "relational_database"},
                {"kind": "system_kind", "subject": system("crm"), "system_kind": "Relational Database"},
            ],
            "origin": "user",
            "content": "shop and crm are relational databases.",
            "agent": "claude",
            "model": "opus",
        },
    )

    selected = call_tool("atlas_query", {"sql": "select distinct system_kind from system_kind order by 1"})

    assert selected.splitlines()[1:] == ["relational_database"]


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
        assert accepted == (
            f"Accepted {counted(len(submitted), 'new claim')} and 0 findings that the atlas held already. Task done."
        )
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


class ClaimRow(BaseModel):
    """A claim row as a newer version may write it, with the key that it mentions."""

    id: str
    project: str
    kind: str
    state: str
    record: str
    mentions: str
    evidence_kind: str = "report"
    document: str | None = None
    revision: str | None = None


def write_claim_row(data_dir: Path, row: ClaimRow) -> None:
    """Write the row into the database directly, as a newer version would."""
    with Atlases() as atlases, atlases.open(data_dir).writer.begin() as connection:
        connection.execute(
            insert(orm.Claim).values(
                id=row.id,
                project=row.project,
                kind=row.kind,
                state=row.state,
                producer_kind="script",
                producer_name="newer",
                evidence_kind=row.evidence_kind,
                document=row.document,
                revision=row.revision,
                first_line=None if row.document is None else 1,
                last_line=None if row.document is None else 1,
                recorded="2026-01-01T00:00:00+00:00",
                record=row.record,
            )
        )
        connection.execute(insert(orm.Mention).values(claim=row.id, key=row.mentions))


def store_with_an_unrecognized_claim(data_dir: Path) -> None:
    """The shop, and a claim of a statement kind that this code does not know, written into the database."""
    fill(data_dir, shop())
    record = unrecognized_record()
    write_claim_row(
        data_dir,
        ClaimRow(
            id="c-00000000000000ff",
            project=build_test_project().id,
            kind="retention",
            state=State.unverified,
            record=json.dumps(record),
            mentions="dataset:crm/public/customer",
        ),
    )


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


def test_a_stored_name_of_an_open_list_is_read_as_written(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop, and a claim that the system crm is a "Data Lake", stored in that spelling.
    Act: look up the system.
    Assert: the lookup shows the claim with the name as written, as a claim that this version recognizes.
    """
    fill(data_dir, shop())
    statement = KindOfSystem(
        kind="system_kind", subject=SystemRef(kind="system", system=BareName("crm")), system_kind=OtherName("Data Lake")
    )
    claim = Claim.record(
        statement,
        Report(kind="report", origin="user", content="crm is a data lake"),
        Script(kind="script", name="newer"),
        datetime(2026, 1, 1, tzinfo=UTC),
    )
    write_claim_row(
        data_dir,
        ClaimRow(
            id=claim.id,
            project=build_test_project().id,
            kind="system_kind",
            state=State.unverified,
            record=claim.model_dump_json(),
            mentions="system:crm",
        ),
    )

    about = call_tool("atlas_about", {"key": "system:crm"})

    assert ("Data Lake" in about, "not recognized" in about) == (True, False)


def test_a_declaration_records_each_statement_that_parses(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a project.
    Act: declare a system and a system kind without a character that is not blank, in one call.
    Assert: the tool records the system, lists the problem of the kind, and the system is declared.
    """
    base = {"project": locate_project(call_tool, tmp_path)}

    declared = refusal(
        call_tool,
        "atlas_declare",
        {
            **base,
            "statements": [
                {"kind": "system", "ref": system("shop")},
                {"kind": "system_kind", "subject": system("shop"), "system_kind": " "},
            ],
            "origin": "user",
            "content": "shop is a system.",
            "agent": "claude",
            "model": "opus",
        },
    )
    things = call_tool("atlas_query", {"sql": "select key from thing order by 1"})

    assert declared.splitlines()[0] == (
        "Recorded 1 claims and refused the statements below. Declare again only the refused statements, corrected."
    )
    assert "- statements.1.system_kind.system_kind: must be a known name" in declared
    assert "system:shop" in things.splitlines()


def tracked_notes(tmp_path: Path, call_tool: ToolCaller) -> tuple[dict[str, object], Path, str]:
    """
    A project that tracks one note, read once: the arguments of the project, the path of the note and the revision
    that the read stored.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    notes = tmp_path / "notes"
    notes.mkdir()
    note = notes / "customer.txt"
    note.write_text("A customer is a person who buys.\n", encoding="utf-8")
    call_tool("atlas_track_documents", {**base, "path": str(notes), "kind": "meeting_notes"})
    call_tool("atlas_read_tracked", base)
    revision = call_tool(
        "atlas_query",
        {"sql": "select revision from document where document = :document", "parameters": {"document": NOTE}},
    ).splitlines()[-1]
    return base, note, revision


NOTE = "documents:notes/customer.txt"


def unrecognized_passage_record(revision: str, evidence: str) -> str:
    """
    The record of a claim of a statement kind that this code does not know, citing the first line of the note as
    evidence of the kind given: a passage, or a kind that this code does not know.
    """
    return json.dumps(
        {
            "id": "c-00000000000000aa",
            "statement": {"kind": "retention", "subject": "dataset:crm/public/customer", "days": 30},
            "evidence": {
                "kind": evidence,
                "document": NOTE,
                "revision": revision,
                "first_line": 1,
                "last_line": 1,
                "quote": "A customer is a person who buys.",
            },
            "producer": {"kind": "script", "name": "newer"},
            "recorded": "2026-01-01T00:00:00Z",
        }
    )


@pytest.mark.parametrize(
    ("evidence", "changed", "state"),
    [
        pytest.param(
            "passage", "A customer is a person who buys.\nA buyer is a customer.\n", "unverified", id="its quote stays"
        ),
        pytest.param("passage", "A customer is a party.\n", "stale", id="its quote goes"),
        pytest.param("telepathy", "A customer is a party.\n", "unverified", id="its evidence does not parse"),
    ],
)
def test_a_changed_source_keeps_an_unrecognized_claim_by_its_quote(
    tmp_path: Path, data_dir: Path, call_tool: ToolCaller, evidence: str, changed: str, state: str
) -> None:
    """
    Arrange: a tracked note, and a claim that cites it, of a statement kind that this code does not know.
    Act: change the note and read it again.
    Assert: the claim keeps its state when its quote stays and turns stale when it goes, as each other claim; a
    claim whose evidence does not parse keeps its state.
    """
    base, note, revision = tracked_notes(tmp_path, call_tool)
    write_claim_row(
        data_dir,
        ClaimRow(
            id="c-00000000000000aa",
            project=str(base["project"]),
            kind="retention",
            state=State.unverified,
            record=unrecognized_passage_record(revision, evidence),
            mentions="dataset:crm/public/customer",
            evidence_kind="passage",
            document=NOTE,
            revision=revision,
        ),
    )
    note.write_text(changed, encoding="utf-8")

    call_tool("atlas_read_tracked", base)

    stored = call_tool(
        "atlas_query", {"sql": "select state from claim where id = :id", "parameters": {"id": "c-00000000000000aa"}}
    )
    assert stored.splitlines()[-1] == state


def test_a_state_change_of_an_unrecognized_claim_keeps_each_index_row(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop, and a claim of a statement kind that this code does not know, which holds the thing row of
    system:crm as a newer version wrote it. The script claim of the shop also declares system:crm.
    Act: a person rejects the unrecognized claim.
    Assert: the claim is rejected and system:crm keeps its thing row.
    """
    store_with_an_unrecognized_claim(data_dir)
    with Atlases() as atlases, atlases.open(data_dir).writer.begin() as connection:
        connection.execute(update(orm.Thing).where(orm.Thing.key == "system:crm").values(claim="c-00000000000000ff"))

    call_tool(
        "atlas_record_verdicts",
        {
            "project": build_test_project().id,
            "judgments": [{"outcome": "rejected", "claim": "c-00000000000000ff", "reason": "not_stated"}],
            "person": "jane-doe",
        },
    )

    state = call_tool(
        "atlas_query", {"sql": "select state from claim where id = :id", "parameters": {"id": "c-00000000000000ff"}}
    )
    things = call_tool("atlas_query", {"sql": "select key from thing order by 1"})
    assert (state.splitlines()[-1], "system:crm" in things.splitlines()) == ("rejected", True)


def test_a_task_keeps_an_accepted_claim_that_does_not_parse(
    tmp_path: Path, data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a claimed extract task whose claims accepted so far hold one that this code does not parse.
    Act: submit a finding whose quote is not in the unit, and ask for the progress.
    Assert: the finding is refused with an attempt left, the progress answers, and the task keeps the entry as
    stored.
    """
    base, _, _ = tracked_notes(tmp_path, call_tool)
    call_tool(
        "atlas_plan", {**base, "batches": [{"name": "notes", "slices": whole_documents(call_tool("atlas_map", base))}]}
    )
    claimed = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "notes", "agent": "atlas-extractor", "model": "h"}
    )
    entry = json.loads(unrecognized_record_text())
    with Atlases() as atlases, atlases.open(data_dir).writer.begin() as connection:
        connection.execute(update(orm.Task).where(orm.Task.id == task_id_of(claimed)).values(accepted=[entry]))

    refused = refusal(
        call_tool,
        "atlas_submit_findings",
        {
            **base,
            "task_id": task_id_of(claimed),
            "findings": [
                {
                    "statement": {
                        "kind": "description",
                        "subject": dataset("shop", "crm", "customer"),
                        "text": "A person who buys.",
                    },
                    "first_line": 1,
                    "last_line": 1,
                    "quote": "not in the note",
                }
            ],
        },
    )
    progress = call_tool("atlas_progress", base)

    with Atlases() as atlases, atlases.open(data_dir).writer.connect() as connection:
        accepted = connection.scalar(select(orm.Task.accepted).where(orm.Task.id == task_id_of(claimed)))
    assert refused.startswith("Accepted 0 findings, of which the atlas held 0 already, and refused the findings below.")
    assert "extract:" in progress
    assert accepted == [entry]


def unrecognized_record_text() -> str:
    return json.dumps(unrecognized_record())


def test_a_verdict_that_this_version_does_not_recognize_is_shown_and_exported(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop, and a verdict on the claim of system:crm with a method that this code does not know.
    Act: look up the system and export the atlas.
    Assert: the lookup shows the verdict as stored, and the export passes validation.
    """
    claims = shop()
    fill(data_dir, claims)
    declared = next(claim for claim in claims if claim.statement.kind == "system")
    record = json.dumps(
        {
            "outcome": "upheld",
            "claim": declared.id,
            "producer": {"kind": "person", "name": "jane-doe"},
            "recorded": "2026-01-01T00:00:00Z",
            "method": "replayed",
        }
    )
    with Atlases() as atlases, atlases.open(data_dir).writer.begin() as connection:
        connection.execute(
            insert(orm.Verdict).values(
                claim=declared.id,
                outcome="upheld",
                producer_kind="person",
                producer_name="jane-doe",
                recorded="2026-01-01T00:00:00+00:00",
                record=record,
            )
        )

    about = call_tool("atlas_about", {"key": "system:crm"})
    exported = call_tool("atlas_export", {"path": str(tmp_path / "atlas.zip")})

    assert f"a verdict not recognized by this version: {record}" in about
    assert exported.splitlines()[-1] == "validation: passed"


def test_a_claim_of_a_state_that_this_version_does_not_know_is_unrecognized(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop, and a claim that this code parses, stored with a state that it does not know.
    Act: look up the thing it mentions, and export the atlas.
    Assert: the lookup lists the claim as not recognized with the state as stored, and the export lists it.
    """
    claim = from_user({"kind": "name", "subject": system("crm"), "name": "Customer records"})
    fill(data_dir, shop())
    write_claim_row(
        data_dir,
        ClaimRow(
            id=claim.id,
            project=build_test_project().id,
            kind="name",
            state="disputed",
            record=claim.model_dump_json(),
            mentions="system:crm",
        ),
    )

    about = call_tool("atlas_about", {"key": "system:crm"})
    report = call_tool("atlas_export_gaps", {})

    assert f"  name | {claim.id} disputed: " in about
    assert f"  {claim.id} name: " in report
