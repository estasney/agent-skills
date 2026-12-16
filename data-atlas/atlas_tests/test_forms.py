import asyncio
from datetime import time
from pathlib import Path

import pytest
from pydantic import JsonValue, TypeAdapter, ValidationError

from data_atlas import forms, model
from data_atlas.mcp import server
from data_atlas.sources import cut
from data_atlas.write import write

from .live import (
    DEFINED_LINE,
    FACT_SALE,
    MIGRATE,
    STAGING,
    TRANSCRIPT,
    ask,
    blocks,
    live,
    unlinked,
)

T = TRANSCRIPT


def wwi() -> list[forms.Meaning | forms.Thing | forms.Link]:
    return [
        forms.Meaning(piece=f"{T}#6", term="revenue excluding tax"),
        forms.Thing(piece=f"{FACT_SALE}#1", kind="table", name="Fact.Sale"),
        forms.Thing(piece=f"{FACT_SALE}#16", kind="field", name="Total Excluding Tax", part_of="Fact.Sale"),
        forms.Thing(piece=f"{STAGING}#1", kind="table", name="Integration.Sale_Staging"),
        forms.Thing(
            piece=f"{STAGING}#16", kind="field", name="Total Excluding Tax", part_of="Integration.Sale_Staging"
        ),
        forms.Link(
            piece=f"{MIGRATE}#1",
            kind="read_by",
            step="Integration.MigrateStagedSaleData",
            sources=["Integration.Sale_Staging.Total Excluding Tax"],
        ),
        forms.Link(
            piece=f"{MIGRATE}#51",
            kind="derived",
            to="Fact.Sale.Total Excluding Tax",
            sources=["Integration.Sale_Staging.Total Excluding Tax"],
            step="Integration.MigrateStagedSaleData",
            code=True,
        ),
    ]


def test_wwi_forms_in_two_fresh_workspaces_make_the_same_statements(tmp_path: Path) -> None:
    first = forms.recorded(live(tmp_path / "one"), list(wwi()))
    second = forms.recorded(live(tmp_path / "two"), list(wwi()))
    assert [outcome.outcome for outcome in first.graphs] == ["stored"] * 7, first
    assert [outcome.id for outcome in first.graphs] == [outcome.id for outcome in second.graphs]


def test_the_same_forms_twice_in_one_workspace_are_stored_once(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    first = forms.recorded(workspace, list(wwi()))
    size = len(workspace.quads())
    second = forms.recorded(workspace, list(wwi()))
    assert [outcome.outcome for outcome in second.graphs] == ["unchanged"] * 7, second
    assert {outcome.id for outcome in first.graphs} == {outcome.id for outcome in second.graphs}
    assert len(workspace.quads()) == size


def test_one_form_twice_in_one_call_is_stored_once(tmp_path: Path) -> None:
    form = forms.Meaning(piece=f"{T}#6", term="revenue excluding tax")
    written = forms.recorded(live(tmp_path), [form, form])
    assert [outcome.outcome for outcome in written.graphs] == ["stored"], written


def test_speaker_time_and_quote_come_from_the_piece(tmp_path: Path) -> None:
    graph = forms.graph_of(live(tmp_path), forms.Meaning(piece=f"{T}#6", term="revenue excluding tax"))
    match graph:
        case {
            "prov:wasAttributedTo": {"rdfs:label": "Tomas Reyes"},
            "prov:wasDerivedFrom": {"oa:hasSelector": [{"oa:exact": str() as quote}, {"rdf:value": "t=00:01:48"}]},
            "@graph": [{"skos:definition": str() as stored, **rest}, *_],
        }:
            assert quote == stored == DEFINED_LINE and "skos:note" not in rest
        case other:
            raise AssertionError(other)


@pytest.mark.parametrize(
    "form, why",
    [
        (forms.Meaning(piece=f"{T}#999", term="profit"), "pieces, not 999"),
        (forms.Meaning(piece="corpus/none.md#1", term="profit"), "was not read"),
        (forms.Meaning(piece=f"{T}#10", term="stock movement"), "term 'stock movement' is not in piece"),
        (forms.Meaning(piece=f"{T}#10", term="profit", aliases=["margin"]), "alias 'margin'"),
        (forms.Meaning(piece=f"{T}#10", term="profit", code_list="ledger"), "code_list 'ledger'"),
        (forms.Thing(piece=f"{FACT_SALE}#1", kind="table", name="Fact.Order"), "name 'Fact.Order'"),
        (forms.Thing(piece=f"{FACT_SALE}#16", kind="field", name="Total Excluding Tax", part_of="Sales"), "part_of"),
        (forms.Thing(piece=f"{FACT_SALE}#1", kind="table", name="Fact.Sale", owner="Finance"), "owner 'Finance'"),
        (forms.Thing(piece=f"{FACT_SALE}#1", kind="table", name="Fact.Sale", rules=["no nulls"]), "rule 'no nulls'"),
        (forms.Link(piece=f"{T}#10", kind="same", to="profit", sources=["margin"]), "source 'margin'"),
        (
            forms.Link(piece=f"{MIGRATE}#51", kind="made_by", to="Fact.Sale", step="Nightly load"),
            "step 'Nightly load'",
        ),
        (forms.Comment(piece=f"{T}#10", kind="question", target="profit", about="margin"), "about 'margin'"),
        (forms.Comment(piece=f"{T}#11", kind="dispute", target="urn:atlas:statement:none"), "target"),
        (forms.Meaning(piece=f"{T}#10", term="profit", cites=["the ledger"]), "cites 'the ledger'"),
        (forms.Meaning(piece=f"{T}#10", term="profit", revises="urn:atlas:statement:none"), "revises"),
        (forms.Link(based_on=["urn:atlas:statement:none"], kind="same", to="profit", sources=["revenue"]), "based_on"),
    ],
)
def test_a_value_that_points_at_nothing_is_refused(tmp_path: Path, form: forms.Filled, why: str) -> None:
    workspace = live(tmp_path)
    size = len(workspace.quads())
    with pytest.raises(ValueError, match="nothing written") as raised:
        forms.recorded(workspace, [forms.Meaning(piece=f"{T}#10", term="profit"), form])
    assert why in str(raised.value), raised.value
    assert len(workspace.quads()) == size


def test_wwi_chain_reads_through_a_stated_link_form(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    forms.recorded(workspace, list(wwi()))
    tie = forms.Link(piece=f"{T}#6", kind="derived", to="revenue excluding tax", sources=["Fact.Sale"])
    assert [outcome.outcome for outcome in forms.recorded(workspace, [tie]).graphs] == ["stored"]
    found = ask(workspace, "revenue excluding tax", "meaning")
    match [lines[1:] for lines in blocks(found) if lines[0].startswith("From revenue excluding tax")]:
        case [[held, moved, stop, _]]:
            assert held.startswith("revenue excluding tax") and "Fact.Sale" in held, held
            assert "MigrateStagedSaleData" in moved, moved
            assert unlinked(stop), stop
        case other:
            raise AssertionError((other, found.text))


@pytest.mark.parametrize(
    "raw",
    [
        {"kind": "reply", "target": "x", "piece": "s#1", "adms:status": "resolved"},
        {"kind": "question", "target": "x", "settles": "resolved", "piece": "s#1"},
        {"kind": "reply", "target": "x", "piece": "s#1", "settles": "done"},
        {"kind": "dispute", "target": "x", "piece": "s#1", "text": "no"},
        {"kind": "dispute", "target": "x", "based_on": ["urn:atlas:x"]},
        {"kind": "note", "target": "x", "piece": "s#1"},
        {"kind": "question", "target": "x", "about": "y", "said_by": "A", "piece": "s#1"},
        {"kind": "question", "target": "x", "piece": "s#1", "text": "What is it?"},
    ],
)
def test_comment_off_form_cannot_be_built(raw: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(forms.Comment).validate_python(raw)


@pytest.mark.parametrize(
    "form, raw",
    [
        (forms.Meaning, {"term": "t", "piece": "s#1", "status": "resolved"}),
        (forms.Meaning, {"term": "t"}),
        (forms.Meaning, {"term": "t", "based_on": ["urn:atlas:x"]}),
        (forms.Meaning, {"term": "t", "piece": "s#1", "based_on": ["urn:atlas:x"]}),
        (forms.Meaning, {"term": "t", "piece": "s"}),
        (forms.Meaning, {"term": "t", "piece": "s#0"}),
        (forms.Meaning, {"term": "t", "source": "s", "quote": "t q"}),
        (forms.Meaning, {"term": "t", "piece": "s#1", "definition": "d"}),
        (forms.Meaning, {"term": "t", "piece": "s#1", "said_by": "A"}),
        (forms.Meaning, {"term": "t", "piece": "s#1", "at": "00:01:00"}),
        (forms.Thing, {"name": "n", "kind": "column", "piece": "s#1"}),
        (forms.Thing, {"name": "n", "kind": "field", "piece": "s#1"}),
        (forms.Thing, {"name": "n", "kind": "table", "piece": "s#1", "description": "d"}),
        (forms.Link, {"kind": "same", "to": "a", "sources": ["b"], "step": "s", "piece": "s#1"}),
        (forms.Link, {"kind": "derived", "to": "a", "sources": [], "piece": "s#1"}),
        (forms.Link, {"kind": "derived", "to": "a", "sources": ["b"], "step_does": "d", "piece": "s#1"}),
        (forms.Link, {"kind": "derived", "to": "a", "sources": ["b"], "code": "SELECT 1", "piece": "s#1"}),
        (forms.Comment, {"kind": "withdraw", "target": "a", "text": "r", "piece": "s#1"}),
        (forms.Comment, {"kind": "question", "target": "x", "ask_kind": "whatever", "piece": "s#1"}),
    ],
)
def test_off_form_cannot_be_built(form: type[forms.Form], raw: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        form.model_validate(raw)


def objects(schema: JsonValue) -> list[dict[str, JsonValue]]:
    match schema:
        case dict() if isinstance(schema.get("properties"), dict):
            return [schema, *(inner for value in schema.values() for inner in objects(value))]
        case dict():
            return [inner for value in schema.values() for inner in objects(value)]
        case list():
            return [inner for value in schema for inner in objects(value)]
        case _:
            return []


def test_write_tools_take_closed_forms_only() -> None:
    tools = {tool.name: tool for tool in asyncio.run(server().list_tools())}
    assert "write_graphs" not in tools
    assert "withdraw" not in tools
    for name in ("record_meaning", "record_thing", "record_link", "comment"):
        found = objects(TypeAdapter(JsonValue).validate_python(tools[name].parameters))[1:]
        assert found, name
        assert all(item.get("additionalProperties") is False for item in found), name


TYPED = {"text", "quote", "said_by", "said_at", "at", "description", "step_does", "definition", "note", "says"}


def test_no_write_tool_takes_a_typed_field() -> None:
    tools = {tool.name: tool for tool in asyncio.run(server().list_tools())}
    for name in ("record_meaning", "record_thing", "record_link", "comment"):
        found = objects(TypeAdapter(JsonValue).validate_python(tools[name].parameters))[1:]
        fields = {field for item in found if isinstance(item["properties"], dict) for field in item["properties"]}
        assert not TYPED & fields, (name, TYPED & fields)


def test_reply_mark_on_its_statement_is_refused(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    graph = forms.graph_of(
        workspace, forms.Comment(kind="reply", piece=f"{T}#11", target="urn:atlas:statement:x", settles="resolved")
    )
    assert isinstance(graph, dict)
    moved = {**graph, "adms:status": "atlas:statement-state/resolved"}
    written = write(workspace, model.Document.model_validate({"@context": {}, "@graph": [moved]}).graph)
    [outcome] = written.graphs
    assert outcome.outcome == "refused" and "off-form" in outcome.causes, outcome


def concepts(graph: JsonValue) -> list[str]:
    match graph:
        case {"@graph": list() as nodes}:
            return [str(node.get("skos:prefLabel")) for node in nodes if isinstance(node, dict)]
        case _:
            return []


def test_a_piece_is_about_every_known_term_in_it(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    form = forms.Meaning(piece=f"{T}#10", term="profit")
    graph = forms.graph_of(workspace, form, ["revenue", "Profit", "tax rate", "rev", "profit chart"])
    assert concepts(graph) == ["profit", "profit chart", "revenue"]


def test_an_undated_dispute_is_kept_with_a_question_for_its_date(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    [claim] = forms.recorded(workspace, [forms.Meaning(piece=f"{T}#10", term="profit")]).graphs
    assert claim.id is not None
    dispute = forms.Comment(kind="dispute", target=claim.id, piece=f"{T}#11")
    written = forms.recorded(workspace, [dispute])
    assert [outcome.outcome for outcome in written.graphs] == ["stored", "stored"], written
    kinds = [question.model_dump_json() for question in written.questions]
    assert any("no-time" in found or "When was" in found for found in kinds), kinds
    assert any("Tomas Reyes" in found for found in kinds), kinds


def test_a_withdrawal_needs_a_dated_piece(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    [claim] = forms.recorded(workspace, [forms.Meaning(piece=f"{T}#10", term="profit")]).graphs
    assert claim.id is not None
    with pytest.raises(ValueError, match="no speaker or no time"):
        forms.recorded(workspace, [forms.Comment(kind="withdraw", target=claim.id, piece=f"{T}#11")])


@pytest.mark.parametrize(
    "kind, text, speaker, at",
    [
        ("transcript", "[00:01:10] Ana Ruiz: Churn means no order\nin 60 days.\n", "Ana Ruiz", time(0, 1, 10)),
        (
            "transcript",
            "WEBVTT\n\n00:01:10.000 --> 00:01:18.000\n<v Ana Ruiz>Churn is 60 days.\n",
            "Ana Ruiz",
            time(0, 1, 10),
        ),
        ("chat", "[2026-12-02T09:00:00Z] Kai Berg: Withdraw faq.md.\n", "Kai Berg", None),
        ("notes", "Raj Patel: For us order_date is the ship date.\n", "Raj Patel", None),
    ],
)
def test_a_turn_is_one_piece_with_its_speaker(kind: str, text: str, speaker: str, at: time | None) -> None:
    *_, last = cut(text, kind)
    assert (last.speaker, last.at) == (speaker, at), last


def test_code_is_cut_by_line_and_documents_by_paragraph() -> None:
    assert [piece.text for piece in cut("CREATE TABLE t (\n  a INT,\n\n  b INT\n)", "code")] == [
        "CREATE TABLE t (",
        "a INT,",
        "b INT",
        ")",
    ]
    assert [
        piece.text for piece in cut("# Guide\nOne line\nsame paragraph.\n\n- item one\n- item two", "document")
    ] == [
        "# Guide",
        "One line\nsame paragraph.",
        "- item one",
        "- item two",
    ]
