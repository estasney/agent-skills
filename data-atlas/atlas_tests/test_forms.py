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
            quote=DEFINED,
            at=time(0, 1, 48),
            said_by="Tomas Reyes",
            term="revenue excluding tax",
            says="definition",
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


def test_wwi_forms_write_the_same_statements_as_the_stored_job(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    written = forms.recorded(workspace, list(wwi()))
    assert [outcome.outcome for outcome in written.graphs] == ["unchanged"] * 4, written


def test_wwi_chain_reads_through_a_stated_link_form(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    forms.recorded(workspace, list(wwi()))
    tie = forms.Link(
        source=TRANSCRIPT,
        quote="We read it from the sale fact",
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
        (forms.Meaning, {"term": "t", "says": "definition", "source": "s", "quote": "t q", "status": "resolved"}),
        (forms.Meaning, {"term": "t", "source": "s", "quote": "t q"}),
        (forms.Meaning, {"term": "t", "says": "definition"}),
        (forms.Meaning, {"term": "t", "says": "definition", "based_on": ["urn:atlas:x"]}),
        (
            forms.Meaning,
            {"term": "t", "says": "definition", "source": "s", "quote": "t q", "based_on": ["urn:atlas:x"]},
        ),
        (forms.Meaning, {"term": "t", "says": "summary", "source": "s", "quote": "t q"}),
        (forms.Meaning, {"term": "t", "definition": "d", "source": "s", "quote": "t q"}),
        (forms.Meaning, {"term": "t", "note": "d", "source": "s", "quote": "t q"}),
        (forms.Thing, {"name": "n", "kind": "column", "source": "s", "quote": "q"}),
        (forms.Thing, {"name": "n", "kind": "field", "source": "s", "quote": "q"}),
        (forms.Link, {"kind": "same", "to": "a", "sources": ["b"], "step": "s", "source": "s", "quote": "q"}),
        (forms.Link, {"kind": "derived", "to": "a", "sources": [], "source": "s", "quote": "q"}),
        (forms.Comment, {"kind": "withdraw", "target": "a", "text": "r", "source": "s", "quote": "q"}),
        (forms.Meaning, {"term": "t", "says": "note", "source": "s", "quote": "t q", "at": "twelve minutes"}),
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
            {"term": "units moved", "says": "definition", "quote": "We count units that left the building."},
        ),
        (
            forms.Meaning,
            {"term": "profit", "aliases": ["margin"], "says": "note", "quote": "Profit is line profit."},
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
            {"term": "line profit", "aliases": ["profit"], "says": "definition", "quote": "il.LineProfit AS Profit"},
        ),
        (forms.Meaning, {"term": "fiscal year", "says": "note", "quote": "I think the fiscal year starts on 1 July."}),
        (forms.Thing, {"name": "Fact.Sale", "kind": "table", "quote": "CREATE TABLE [Fact].[Sale]"}),
    ],
)
def test_words_in_the_quote_are_built(form: type[forms.Form], raw: dict[str, object]) -> None:
    form.model_validate({**raw, "source": "s"})


def test_the_stored_definition_is_the_quote(tmp_path: Path) -> None:
    workspace = live(tmp_path)
    graph = forms.graph_of(
        workspace,
        forms.Meaning(source=TRANSCRIPT, quote=DEFINED, term="revenue excluding tax", says="definition"),
    )
    match graph:
        case {"@graph": [{"skos:definition": str() as stored, **rest}]}:
            assert stored == DEFINED and "skos:note" not in rest
        case other:
            raise AssertionError(other)


def test_meaning_tool_offers_no_free_text() -> None:
    tools = {tool.name: tool for tool in asyncio.run(server().list_tools())}
    found = objects(TypeAdapter(JsonValue).validate_python(tools["record_meaning"].parameters))
    [properties] = [
        properties for item in found if isinstance(properties := item["properties"], dict) and "term" in properties
    ]
    assert not {"definition", "note", "based_on"} & properties.keys()
    assert properties["says"] == {"enum": ["definition", "note"], "type": "string"}
