import asyncio
from datetime import UTC, datetime, time
from pathlib import Path

import pytest
from pydantic import JsonValue, TypeAdapter, ValidationError

from data_atlas import forms, model
from data_atlas.mcp import server
from data_atlas.write import write

from .live import (
    DEFINED,
    DEFINED_LINE,
    DEVON_LINE,
    FACT_SALE,
    MIGRATE,
    STAGING,
    TRANSCRIPT,
    ask,
    blocks,
    live,
    unlinked,
)

WHEN = datetime(2026, 11, 4, 10, tzinfo=UTC)


def wwi() -> list[forms.Meaning | forms.Thing | forms.Link]:
    return [
        forms.Meaning(
            source=TRANSCRIPT,
            quote=DEFINED_LINE,
            at=time(0, 1, 48),
            said_by="Tomas Reyes",
            term="revenue excluding tax",
        ),
        forms.Thing(
            source=FACT_SALE,
            quote="[Total Excluding Tax]  DECIMAL (18, 2) NOT NULL",
            kind="field",
            name="Total Excluding Tax",
            part_of="Fact.Sale",
        ),
        forms.Thing(
            source=STAGING,
            quote="[Total Excluding Tax]     DECIMAL (18, 2) NULL",
            kind="field",
            name="Total Excluding Tax",
            part_of="Integration.Sale_Staging",
        ),
        forms.Link(
            source=MIGRATE,
            quote="INSERT Fact.Sale",
            kind="derived",
            to="Fact.Sale.Total Excluding Tax",
            sources=["Integration.Sale_Staging.Total Excluding Tax"],
            step="Integration.MigrateStagedSaleData",
            step_does="Deletes Fact.Sale rows for staged invoices and inserts the staged rows from Integration.Sale_Staging",
        ),
    ]


def test_wwi_forms_in_two_fresh_workspaces_make_the_same_statements(tmp_path: Path) -> None:
    first = forms.recorded(live(tmp_path / "one"), list(wwi()))
    second = forms.recorded(live(tmp_path / "two"), list(wwi()))
    assert [outcome.outcome for outcome in first.graphs] == ["stored"] * 4, first
    assert [outcome.id for outcome in first.graphs] == [outcome.id for outcome in second.graphs]


def test_the_stored_quote_is_the_source_line_whatever_the_spacing(tmp_path: Path) -> None:
    exact = forms.Thing(
        source=FACT_SALE,
        quote="    [Total Excluding Tax]  DECIMAL (18, 2) NOT NULL,",
        kind="field",
        name="Total Excluding Tax",
        part_of="Fact.Sale",
    )
    loose = exact.model_copy(update={"quote": "[Total Excluding Tax] DECIMAL(18,2) NOT NULL"})
    [one] = forms.recorded(live(tmp_path / "one"), [exact]).graphs
    [two] = forms.recorded(live(tmp_path / "two"), [loose]).graphs
    assert one.id == two.id and one.id is not None


@pytest.mark.parametrize(
    "quote",
    [DEFINED, DEFINED_LINE + " Tax is not in it.", DEFINED_LINE + "\n" + DEVON_LINE],
)
def test_a_quote_that_is_not_one_whole_line_is_refused(tmp_path: Path, quote: str) -> None:
    workspace = live(tmp_path)
    form = forms.Meaning(source=TRANSCRIPT, quote=quote, term="revenue excluding tax")
    with pytest.raises(ValueError, match="not one whole line"):
        forms.recorded(workspace, [form])


def test_wwi_chain_reads_through_a_stated_link_form(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    forms.recorded(workspace, list(wwi()))
    tie = forms.Link(
        source=TRANSCRIPT,
        quote=DEFINED_LINE,
        at=time(0, 1, 48),
        said_by="Tomas Reyes",
        kind="derived",
        to="revenue excluding tax",
        sources=["Fact.Sale"],
    )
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
        {"kind": "reply", "target": "x", "said_by": "A", "said_at": "2026-11-04T10:00:00Z", "adms:status": "resolved"},
        {"kind": "question", "target": "x", "settles": "resolved", "source": "s", "quote": "q"},
        {"kind": "reply", "target": "x", "said_by": "A", "said_at": "2026-11-04T10:00:00Z", "settles": "done"},
        {"kind": "dispute", "target": "x", "text": "no", "source": "s", "quote": "q"},
        {"kind": "note", "target": "x", "source": "s", "quote": "q"},
        {"kind": "question", "target": "x", "about": "y", "said_by": "A", "source": "s", "quote": "q", "x": 1},
    ],
)
def test_comment_off_form_cannot_be_built(raw: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(forms.Comment).validate_python(raw)


@pytest.mark.parametrize(
    "form, raw",
    [
        (forms.Meaning, {"term": "t", "source": "s", "quote": "t q", "status": "resolved"}),
        (forms.Meaning, {"term": "t", "says": "definition", "source": "s", "quote": "t q"}),
        (forms.Meaning, {"term": "t"}),
        (forms.Meaning, {"term": "t", "based_on": ["urn:atlas:x"]}),
        (forms.Meaning, {"term": "t", "source": "s", "quote": "t q", "based_on": ["urn:atlas:x"]}),
        (forms.Comment, {"kind": "dispute", "target": "x", "text": "no", "source": "s", "quote": "q"}),
        (forms.Comment, {"kind": "withdraw", "target": "x", "text": "no", "said_by": "A", "source": "s", "quote": "q"}),
        (forms.Meaning, {"term": "t", "definition": "d", "source": "s", "quote": "t q"}),
        (forms.Meaning, {"term": "t", "note": "d", "source": "s", "quote": "t q"}),
        (forms.Thing, {"name": "n", "kind": "column", "source": "s", "quote": "q"}),
        (forms.Thing, {"name": "n", "kind": "field", "source": "s", "quote": "q"}),
        (forms.Link, {"kind": "same", "to": "a", "sources": ["b"], "step": "s", "source": "s", "quote": "q"}),
        (forms.Link, {"kind": "derived", "to": "a", "sources": [], "source": "s", "quote": "q"}),
        (forms.Comment, {"kind": "withdraw", "target": "a", "text": "r", "source": "s", "quote": "q"}),
        (forms.Meaning, {"term": "t", "source": "s", "quote": "t q", "at": "twelve minutes"}),
        (forms.Comment, {"kind": "question", "target": "x", "ask_kind": "whatever", "source": "s", "quote": "q"}),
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


def test_reply_mark_on_its_statement_is_refused(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    graph = forms.graph_of(
        workspace,
        forms.Comment(
            kind="reply",
            source=TRANSCRIPT,
            quote=DEFINED,
            target="urn:atlas:statement:x",
            said_by="Tomas Reyes",
            said_at=WHEN,
            settles="resolved",
        ),
    )
    assert isinstance(graph, dict)
    moved = {**graph, "adms:status": "atlas:statement-state/resolved"}
    written = write(workspace, model.Document.model_validate({"@context": {}, "@graph": [moved]}).graph)
    [outcome] = written.graphs
    assert outcome.outcome == "refused" and "off-form" in outcome.causes, outcome


@pytest.mark.parametrize(
    "form, raw",
    [
        (
            forms.Meaning,
            {"term": "units moved", "quote": "We count units that left the building."},
        ),
        (
            forms.Meaning,
            {"term": "profit", "aliases": ["margin"], "quote": "Profit is line profit."},
        ),
        (forms.Meaning, {"term": "status", "code": "9", "quote": "Status 3 means shipped."}),
        (forms.Thing, {"name": "Fact.Order", "kind": "table", "quote": "CREATE TABLE [Fact].[Sale]"}),
        (
            forms.Thing,
            {
                "name": "Fact.Sale",
                "kind": "table",
                "description": "one row per line",
                "quote": "CREATE TABLE [Fact].[Sale]",
            },
        ),
    ],
)
def test_words_not_in_the_quote_cannot_be_built(form: type[forms.Form], raw: dict[str, object]) -> None:
    with pytest.raises(ValidationError, match="not in the quote"):
        form.model_validate({**raw, "source": "s"})


@pytest.mark.parametrize(
    "form, raw",
    [
        (
            forms.Meaning,
            {"term": "line profit", "aliases": ["profit"], "quote": "il.LineProfit AS Profit"},
        ),
        (forms.Meaning, {"term": "fiscal year", "quote": "I think the fiscal year starts on 1 July."}),
        (forms.Thing, {"name": "Fact.Sale", "kind": "table", "quote": "CREATE TABLE [Fact].[Sale]"}),
    ],
)
def test_words_in_the_quote_are_built(form: type[forms.Form], raw: dict[str, object]) -> None:
    form.model_validate({**raw, "source": "s"})


def test_the_stored_text_is_the_quote(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    graph = forms.graph_of(
        workspace, forms.Meaning(source=TRANSCRIPT, quote=DEFINED_LINE, term="revenue excluding tax")
    )
    match graph:
        case {"@graph": [{"skos:definition": str() as stored, **rest}]}:
            assert stored == DEFINED_LINE and "skos:note" not in rest
        case other:
            raise AssertionError(other)


def test_meaning_tool_offers_no_free_text_and_no_kind_of_text() -> None:
    tools = {tool.name: tool for tool in asyncio.run(server().list_tools())}
    found = objects(TypeAdapter(JsonValue).validate_python(tools["record_meaning"].parameters))
    [properties] = [
        properties for item in found if isinstance(properties := item["properties"], dict) and "term" in properties
    ]
    assert not {"definition", "note", "says", "based_on"} & properties.keys()


def concepts(graph: JsonValue) -> list[str]:
    match graph:
        case {"@graph": list() as nodes}:
            return [str(node.get("skos:prefLabel")) for node in nodes if isinstance(node, dict)]
        case _:
            return []


def test_a_line_is_about_every_known_term_in_it(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    form = forms.Meaning(source=TRANSCRIPT, quote=DEVON_LINE, term="profit")
    graph = forms.graph_of(workspace, form, ["revenue", "Profit", "tax rate", "rev", "profit chart"])
    assert concepts(graph) == ["profit", "profit chart", "revenue"]


def test_one_batch_makes_each_line_about_the_terms_of_the_others(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    one = forms.Meaning(source=TRANSCRIPT, quote=DEVON_LINE, term="profit")
    two = forms.Meaning(source=TRANSCRIPT, quote=DEFINED_LINE, term="revenue")
    graph = forms.graph_of(workspace, one, forms.terms_in(workspace, [one, two]))
    assert "revenue" in concepts(graph)


def test_an_undated_dispute_is_kept_with_a_question_for_its_date(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    [claim] = forms.recorded(
        workspace,
        [forms.Meaning(source=TRANSCRIPT, quote=DEVON_LINE, at=time(0, 3, 52), said_by="Devon Pike", term="profit")],
    ).graphs
    assert claim.id is not None
    dispute = forms.Comment(
        kind="dispute",
        target=claim.id,
        text="Profit is line profit, not revenue minus tax.",
        said_by="Tomas Reyes",
        source=TRANSCRIPT,
        quote="[00:04:03] Tomas Reyes: No. Profit is line profit. It is on the invoice line already. It is the price of the line less the cost price of the units. Tax has no part in it.",
        at=time(0, 4, 3),
    )
    written = forms.recorded(workspace, [dispute])
    assert [outcome.outcome for outcome in written.graphs] == ["stored", "stored"], written
    kinds = [question.model_dump_json() for question in written.questions]
    assert any("no-time" in found or "When was" in found for found in kinds), kinds
