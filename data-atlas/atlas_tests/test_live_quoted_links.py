import json
import shutil
from pathlib import Path

from pydantic import JsonValue
from rdflib import RDFS, SKOS, URIRef

from data_atlas import model
from data_atlas.answer import Answer, answer
from data_atlas.report import Finding, report
from data_atlas.sources import latest, snapshot_key
from data_atlas.store import Workspace
from data_atlas.terms import cr
from data_atlas.write import Outcome, write

from .live import SOFTWARE, TOMAS, TRANSCRIPT, quoted

POPULATE = "corpus/dw/Application/Stored Procedures/Configuration_PopulateLargeSaleTable.sql"
UPDATES = "corpus/oltp/Integration/Stored Procedures/GetSaleUpdates.sql"
STEP = "Integration.Configuration_PopulateLargeSaleTable"
FROM_STAGING = "Fact.Sale.Total Excluding Tax <- Integration.Sale_Staging.Total Excluding Tax"


def live6(tmp_path: Path) -> Workspace:
    shutil.copytree(Path(__file__).parent / "fixtures" / "wwi-live-6" / ".atlas", tmp_path / ".atlas")
    return Workspace(tmp_path / ".atlas")


def labelled(workspace: Workspace, label: str) -> list[URIRef]:
    return sorted(
        {
            s
            for predicate in (RDFS.label, SKOS.prefLabel)
            for s, _, o, _ in workspace.quads(None, predicate, None, None)
            if str(o) == label and isinstance(s, URIRef)
        }
    )


def field(workspace: Workspace, table: str, name: str) -> str:
    named = set(labelled(workspace, name))
    match sorted(
        {str(o) for t in labelled(workspace, table) for _, _, o, _ in workspace.quads(t, cr().field, None, None)}
        & {str(n) for n in named}
    ):
        case [first, *_]:
            return first
        case other:
            raise AssertionError((table, name, other))


def node(workspace: Workspace, label: str) -> str:
    match labelled(workspace, label):
        case [first, *_]:
            return str(first)
        case other:
            raise AssertionError((label, other))


def populate_text(workspace: Workspace) -> str:
    version = latest(workspace, POPULATE)
    assert version is not None
    text = workspace.snapshot(snapshot_key(str(version)))
    assert text is not None
    return text


def insert_select(workspace: Workspace) -> str:
    text = populate_text(workspace)
    start = text.index("INSERT Fact.Sale WITH (TABLOCK)")
    end = text.index("FROM Fact.Sale", start) + len("FROM Fact.Sale")
    return text[start:end]


def staging_load(workspace: Workspace, evidence: JsonValue | None) -> JsonValue:
    target = field(workspace, "Fact.Sale", "Total Excluding Tax")
    source = field(workspace, "Integration.Sale_Staging", "Total Excluding Tax")
    step = node(workspace, STEP)
    graph: dict[str, JsonValue] = {
        "@id": "_:s_populate",
        "@graph": [
            {"@id": step, "@type": "prov:Activity", "rdfs:label": STEP},
            {
                "@id": target,
                "prov:wasDerivedFrom": source,
                "prov:qualifiedDerivation": {
                    "@type": "prov:Derivation",
                    "prov:entity": source,
                    "prov:hadActivity": step,
                },
            },
        ],
    }
    return graph if evidence is None else {**graph, "prov:wasDerivedFrom": evidence}


def self_load(workspace: Workspace) -> JsonValue:
    table = node(workspace, "Fact.Sale")
    step = node(workspace, STEP)
    return {
        "@id": "_:s_self",
        "prov:wasDerivedFrom": quoted(workspace, POPULATE, insert_select(workspace)),
        "@graph": [
            {
                "@id": step,
                "@type": "prov:Activity",
                "rdfs:label": STEP,
                "dct:description": "Copies Fact.Sale rows back into Fact.Sale with new dates",
                "prov:used": table,
            },
            {"@id": table, "prov:wasGeneratedBy": step},
        ],
    }


def statement_of(workspace: Workspace, words: str) -> str:
    found = {
        str(statement)
        for selector, _, _, _ in workspace.quads(None, URIRef("http://www.w3.org/ns/oa#exact"), None, None)
        if str(next(iter(workspace.quads(selector, URIRef("http://www.w3.org/ns/oa#exact"), None, None)))[2]) == words
        for resource, _, _, _ in workspace.quads(None, URIRef("http://www.w3.org/ns/oa#hasSelector"), selector, None)
        for statement, _, _, _ in workspace.quads(
            None, URIRef("http://www.w3.org/ns/prov#wasDerivedFrom"), resource, None
        )
        if "statement" in str(statement)
    }
    match sorted(found):
        case [first, *_]:
            return first
        case other:
            raise AssertionError((words, other))


def false_link(workspace: Workspace) -> str:
    return next(
        str(statement)
        for statement in {
            s
            for s, _, _, _ in workspace.quads(None, URIRef("http://www.w3.org/ns/prov#wasDerivedFrom"), None, None)
            if "statement" in str(s)
        }
        if any(str(o) == STEP for _, _, o, _ in workspace.quads(None, RDFS.label, None, statement))
        and any(workspace.quads(None, URIRef("http://www.w3.org/ns/prov#qualifiedDerivation"), None, statement))
    )


def withdrawn(statement: str) -> JsonValue:
    reason = "The quoted INSERT line reads from Fact.Sale, not Integration.Sale_Staging"
    return {
        "@id": "_:s_withdraw",
        "prov:wasAttributedTo": SOFTWARE,
        "prov:wasDerivedFrom": "_:s_self",
        "dct:description": reason,
        "@graph": [
            {
                "@id": statement,
                "prov:wasInvalidatedBy": {
                    "@type": "prov:Activity",
                    "prov:wasAssociatedWith": SOFTWARE,
                    "prov:endedAtTime": "2026-12-14T22:30:00Z",
                    "dct:description": reason,
                },
            }
        ],
    }


def send(workspace: Workspace, graphs: list[JsonValue]) -> list[Outcome]:
    return write(workspace, model.Document.model_validate({"@context": {}, "@graph": graphs}).graph).graphs


def plain(outcome: Outcome) -> list[str]:
    return [
        text
        for text in json.dumps(outcome.model_dump(mode="json")).split('"')
        if "quote" in text.lower() and " " in text
    ]


def lines(found: Answer) -> list[str]:
    return [line.strip() for line in found.text.splitlines() if line.strip()]


def test_live6_link_without_quote_is_refused_with_a_plain_reason(tmp_path: Path) -> None:
    workspace = live6(tmp_path)
    match send(workspace, [staging_load(workspace, None)]):
        case [outcome]:
            assert outcome.outcome == "refused", outcome
            assert any(cause.startswith("no-quote") for cause in outcome.causes), outcome.causes
            assert plain(outcome), outcome
        case other:
            raise AssertionError(other)


def test_live6_quote_not_in_cited_file_is_refused(tmp_path: Path) -> None:
    workspace = live6(tmp_path)
    made_up = "INSERT Fact.Sale SELECT * FROM Integration.Sale_Staging"
    assert made_up not in populate_text(workspace)
    match send(workspace, [staging_load(workspace, quoted(workspace, POPULATE, made_up))]):
        case [outcome]:
            assert outcome.outcome == "refused", outcome
            assert any(cause.startswith("quote-not-in-source") for cause in outcome.causes), outcome.causes
            assert plain(outcome), outcome
        case other:
            raise AssertionError(other)


def test_live6_proposed_link_without_its_own_quote_is_refused(tmp_path: Path) -> None:
    workspace = live6(tmp_path)
    tie = statement_of(workspace, "We read it from the sale fact.")
    held = statement_of(workspace, "[Total Excluding Tax]  DECIMAL (18, 2) NOT NULL")
    rev = node(workspace, "revenue excluding tax")
    proposal: JsonValue = {
        "@id": "_:s_prop",
        "prov:wasAttributedTo": SOFTWARE,
        "prov:wasDerivedFrom": [tie, held],
        "@graph": [{"@id": rev, "prov:wasDerivedFrom": field(workspace, "Fact.Sale", "Total Excluding Tax")}],
    }
    match send(workspace, [proposal]):
        case [outcome]:
            assert outcome.outcome == "refused", outcome
            assert any(cause.startswith("no-quote") for cause in outcome.causes), outcome.causes
        case other:
            raise AssertionError(other)


def test_live6_real_insert_select_is_stored_as_a_step_on_fact_sale(tmp_path: Path) -> None:
    workspace = live6(tmp_path)
    assert [outcome.outcome for outcome in send(workspace, [self_load(workspace)])] == ["stored"]


def test_live6_false_link_is_marked_quote_does_not_name_staging(tmp_path: Path) -> None:
    workspace = live6(tmp_path)
    for view in ["meaning", "derivation"]:
        match [line for line in lines(answer(workspace, "revenue excluding tax", view)) if STEP in line]:
            case [line]:
                assert "quote does not name integration.sale_staging" in line.lower(), line
            case other:
                raise AssertionError((view, other))


def test_live6_tomas_tie_is_marked_not_refused(tmp_path: Path) -> None:
    workspace = live6(tmp_path)
    match [
        line
        for line in lines(answer(workspace, "revenue excluding tax", "meaning"))
        if line.startswith("revenue excluding tax is held in Fact.Sale [") or (TRANSCRIPT in line and "held in" in line)
    ]:
        case [line]:
            assert "quote does not name fact.sale" in line.lower(), line
        case other:
            raise AssertionError(other)
    resent: JsonValue = {
        "@id": "_:s_tie",
        "prov:wasDerivedFrom": quoted(workspace, TRANSCRIPT, "We read it from the sale fact.", "00:01:48"),
        "prov:wasAttributedTo": TOMAS,
        "@graph": [
            {"@id": node(workspace, "revenue excluding tax"), "prov:wasDerivedFrom": node(workspace, "Fact.Sale")}
        ],
    }
    assert [outcome.outcome for outcome in send(workspace, [resent])] in (["stored"], ["unchanged"])


def test_live6_answers_show_each_link_quote(tmp_path: Path) -> None:
    workspace = live6(tmp_path)
    found = lines(answer(workspace, "Fact.Sale", "derivation"))
    match [line for line in found if line.startswith(FROM_STAGING) and "MigrateStagedSaleData" in line]:
        case [line]:
            assert "INSERT Fact.Sale" in line, line
        case other:
            raise AssertionError((other, found))


def test_live6_fact_sale_shows_one_load_from_staging_after_the_fix(tmp_path: Path) -> None:
    workspace = live6(tmp_path)
    assert [outcome.outcome for outcome in send(workspace, [self_load(workspace), withdrawn(false_link(workspace))])][
        -1
    ] == "stored"
    for subject, view in [("Fact.Sale", "derivation"), ("revenue excluding tax", "meaning")]:
        found = lines(answer(workspace, subject, view))
        loads = [line for line in found if line.startswith(FROM_STAGING)]
        assert len(loads) == 1 and "MigrateStagedSaleData" in loads[0], found
        assert not [line for line in found if STEP in line and "Integration.Sale_Staging" in line], found


def test_live6_quoted_links_still_form_the_chain(tmp_path: Path) -> None:
    workspace = live6(tmp_path)
    send(workspace, [self_load(workspace), withdrawn(false_link(workspace))])
    found = lines(answer(workspace, "revenue excluding tax", "meaning"))
    start = found.index("From revenue excluding tax:")
    chain = found[start + 1 :]
    held = [line for line in chain if line.startswith("revenue excluding tax is held in Fact.Sale")]
    assert held, chain
    assert any(line.startswith(FROM_STAGING) and "MigrateStagedSaleData" in line for line in chain), chain
    assert any(line.startswith("Integration.Sale_Staging.Total Excluding Tax: stops here") for line in chain), chain
    assert chain[-1].startswith("Question:") and "Integration.Sale_Staging" in chain[-1], chain


def test_live6_get_sale_updates_reads_sales_invoices(tmp_path: Path) -> None:
    workspace = live6(tmp_path)
    step = labelled(workspace, "Integration.GetSaleUpdates")
    read = {
        str(label)
        for s in step
        for _, _, table, _ in workspace.quads(s, URIRef("http://www.w3.org/ns/prov#used"), None, None)
        if isinstance(table, URIRef)
        for _, _, label, _ in workspace.quads(table, RDFS.label, None, None)
    }
    assert {"Sales.Invoices", "Sales.InvoiceLines"} <= read, read
    assert statement_of(workspace, "FROM Sales.Invoices")


def link_rows(workspace: Workspace) -> list[Finding]:
    return [row for row in report(workspace, "links").rows if isinstance(row, Finding)]


def test_live6_link_report_lists_unquoted_links_first(tmp_path: Path) -> None:
    rows = link_rows(live6(tmp_path))
    states = [row.state for row in rows]
    assert "no quote" in states and "quoted" in states, states
    assert states == sorted(states, key=lambda state: state != "no quote"), states
    match [row for row in rows if row.state == "no quote"]:
        case [row]:
            assert row.what == "revenue excluding tax wasDerivedFrom Fact.Sale.Total Excluding Tax", row
        case other:
            raise AssertionError(other)
    assert all(source.quote for row in rows if row.state == "quoted" for source in row.sources), rows
    assert all(row.sources for row in rows if row.state == "quoted"), rows


def test_live6_link_report_marks_the_false_link(tmp_path: Path) -> None:
    rows = link_rows(live6(tmp_path))
    match [
        row
        for row in rows
        if any(source.source == POPULATE for source in row.sources) and "Sale_Staging" in (row.what or "")
    ]:
        case [row]:
            assert "quote does not name integration.sale_staging" in (row.why or "").lower(), row
        case other:
            raise AssertionError(other)


def test_live6_link_report_lists_and_marks_the_tomas_tie(tmp_path: Path) -> None:
    rows = link_rows(live6(tmp_path))
    match [row for row in rows if any(source.source == TRANSCRIPT for source in row.sources)]:
        case [row]:
            assert row.what == "revenue excluding tax wasDerivedFrom Fact.Sale", row
            assert "quote does not name fact.sale" in (row.why or "").lower(), row
        case other:
            raise AssertionError((other, [row.what for row in rows]))


def test_live6_link_report_shows_sales_invoices_read(tmp_path: Path) -> None:
    rows = link_rows(live6(tmp_path))
    match [row for row in rows if row.what == "Integration.GetSaleUpdates used Sales.Invoices"]:
        case [row]:
            assert row.state == "quoted" and [source.quote for source in row.sources] == ["FROM Sales.Invoices"], row
        case other:
            raise AssertionError(other)
