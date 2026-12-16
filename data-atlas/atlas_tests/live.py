import shutil
from pathlib import Path

from pydantic import JsonValue, TypeAdapter

from data_atlas import model
from data_atlas.answer import Answer, answer, topic_questions
from data_atlas.asking import described
from data_atlas.questions import surface
from data_atlas.sources import latest
from data_atlas.store import Workspace
from data_atlas.write import write

from .people import Room, meanings, walk

ASK = "What tables do we get revenue excluding tax from?"


def live(tmp_path: Path) -> Workspace:
    shutil.copytree(Path(__file__).parent / "fixtures" / "wwi-live-5" / ".atlas", tmp_path / ".atlas")
    return Workspace(tmp_path / ".atlas")


def blocks(found: Answer) -> list[list[str]]:
    return [
        [line.strip() for line in block.splitlines() if line.strip()]
        for block in found.text.split("\n\n")
        if block.strip()
    ]


def block(found: Answer, table: str) -> list[str]:
    match [lines for lines in blocks(found) if table in lines[0]]:
        case [lines]:
            return lines
        case many:
            raise AssertionError((table, len(many), found.text))


def unlinked(line: str) -> bool:
    return "no source links it" in line.lower()


def staging_gap(found: Answer) -> list[str]:
    return [gap for gap in found.missing if "Integration.Sale_Staging" in gap]


def staging_questions(found: Answer) -> list[str]:
    return [ask for ask in found.questions if "Integration.Sale_Staging" in ask]


def ask(workspace: Workspace, subject: str, view: str) -> Answer:
    return answer(workspace, subject, view)


TRANSCRIPT = "corpus/transcripts/metrics-review.md"
FACT_SALE = "corpus/dw/Fact/Tables/Sale.sql"
STAGING = "corpus/dw/Integration/Tables/Sale_Staging.sql"
MIGRATE = "corpus/dw/Integration/Stored Procedures/MigrateStagedSaleData.sql"
UPDATES = "corpus/oltp/Integration/Stored Procedures/GetSaleUpdates.sql"
DEFINED = "Revenue excluding tax is the extended price of the invoice line minus the tax amount of that line"
DEFINED_LINE = (
    "[00:01:48] Tomas Reyes: That is bookings, not revenue. Revenue is what we invoiced. "
    "Revenue excluding tax is the extended price of the invoice line minus the tax amount of that line. "
    "It counts on the invoice date, not on the order date. We read it from the sale fact."
)
DEVON_LINE = "[00:03:52] Devon Pike: I built the profit chart. I took profit as revenue minus tax."
TOMAS: JsonValue = {"@type": "prov:Person", "rdfs:label": "Tomas Reyes"}
SOFTWARE: JsonValue = {"@type": "prov:SoftwareAgent"}


def quoted(workspace: Workspace, identifier: str, words: str, at: str | None = None) -> JsonValue:
    version = latest(workspace, identifier)
    assert version is not None, identifier
    selector: JsonValue = {"@type": "oa:TextQuoteSelector", "oa:exact": words}
    if at is not None:
        selector = [
            selector,
            {
                "@type": "oa:FragmentSelector",
                "rdf:value": f"t={at}",
                "dct:conformsTo": "http://www.w3.org/TR/media-frags/",
            },
        ]
    return {"@type": "oa:SpecificResource", "oa:hasSource": str(version), "oa:hasSelector": selector}


def fields(table: str, name: str, label: str, *more: dict[str, JsonValue]) -> list[JsonValue]:
    return [
        {"@id": f"_:{table}", "@type": "cr:RecordSet", "rdfs:label": label, "cr:field": f"_:{name}"},
        {"@id": f"_:{name}", "@type": "cr:Field", "rdfs:label": "Total Excluding Tax"},
        *more,
    ]


def live_graphs(workspace: Workspace) -> list[JsonValue]:
    updates = "il.ExtendedPrice - il.TaxAmount AS [Total Excluding Tax]"
    return [
        {
            "@id": "_:s_def",
            "prov:wasDerivedFrom": quoted(workspace, TRANSCRIPT, DEFINED, "00:01:48"),
            "prov:wasAttributedTo": TOMAS,
            "@graph": [
                {
                    "@id": "_:rev",
                    "@type": "skos:Concept",
                    "skos:prefLabel": "revenue excluding tax",
                    "skos:definition": DEFINED,
                }
            ],
        },
        {
            "@id": "_:s_fs",
            "prov:wasDerivedFrom": quoted(workspace, FACT_SALE, "[Total Excluding Tax]  DECIMAL (18, 2) NOT NULL"),
            "@graph": fields("fs", "fs_tet", "Fact.Sale"),
        },
        {
            "@id": "_:s_ss",
            "prov:wasDerivedFrom": quoted(workspace, STAGING, "[Total Excluding Tax]     DECIMAL (18, 2) NULL"),
            "@graph": fields("ss", "ss_tet", "Integration.Sale_Staging"),
        },
        {
            "@id": "_:s_mig",
            "prov:wasDerivedFrom": quoted(workspace, MIGRATE, "INSERT Fact.Sale"),
            "@graph": [
                {
                    "@id": "_:mig",
                    "@type": "prov:Activity",
                    "rdfs:label": "Integration.MigrateStagedSaleData",
                    "dct:description": "Deletes Fact.Sale rows for staged invoices and inserts the staged rows from Integration.Sale_Staging",
                },
                {
                    "@id": "_:fs_tet",
                    "prov:wasDerivedFrom": "_:ss_tet",
                    "prov:qualifiedDerivation": {
                        "@type": "prov:Derivation",
                        "prov:entity": "_:ss_tet",
                        "prov:hadActivity": "_:mig",
                    },
                },
            ],
        },
        {
            "@id": "_:s_gu",
            "prov:wasDerivedFrom": quoted(workspace, UPDATES, updates),
            "@graph": [
                {
                    "@id": "_:gu",
                    "@type": "prov:Activity",
                    "rdfs:label": "Integration.GetSaleUpdates",
                    "dct:description": "Returns invoice lines changed in a time window as a result set; the caller is not in the sources",
                },
                {
                    "@id": "_:gu_out",
                    "@type": "cr:RecordSet",
                    "rdfs:label": "GetSaleUpdates result",
                    "cr:field": "_:gu_tet",
                },
                {
                    "@id": "_:il",
                    "@type": "cr:RecordSet",
                    "rdfs:label": "Sales.InvoiceLines",
                    "cr:field": ["_:il_ep", "_:il_ta"],
                },
                {"@id": "_:il_ep", "@type": "cr:Field", "rdfs:label": "ExtendedPrice"},
                {"@id": "_:il_ta", "@type": "cr:Field", "rdfs:label": "TaxAmount"},
                {
                    "@id": "_:gu_tet",
                    "@type": "cr:Field",
                    "rdfs:label": "Total Excluding Tax",
                    "prov:wasDerivedFrom": ["_:il_ep", "_:il_ta"],
                    "prov:qualifiedDerivation": [
                        {"@type": "prov:Derivation", "prov:entity": entity, "prov:hadActivity": "_:gu"}
                        for entity in ["_:il_ep", "_:il_ta"]
                    ],
                },
            ],
        },
        {
            "@id": "_:s_link",
            "prov:wasAttributedTo": SOFTWARE,
            "prov:wasDerivedFrom": ["_:s_def", "_:s_fs"],
            "adms:status": "atlas:statement-state/unresolved",
            "@graph": [{"@id": "_:fs_tet", "dct:subject": "_:rev"}],
        },
    ]


def session(workspace: Workspace, more: list[JsonValue]) -> list[str]:
    first = write(workspace, model.Document.model_validate({"@context": {}, "@graph": live_graphs(workspace)}).graph)
    assert {outcome.outcome for outcome in first.graphs} == {"unchanged"}
    written = write(
        workspace, model.Document.model_validate({"@context": {}, "@graph": more}).graph, labels=first.labels
    )
    return [outcome.outcome for outcome in written.graphs]


def stated_tie(workspace: Workspace) -> list[JsonValue]:
    return [
        {
            "@id": "_:s_tie",
            "prov:wasDerivedFrom": quoted(workspace, TRANSCRIPT, "We read it from the sale fact", "00:01:48"),
            "prov:wasAttributedTo": TOMAS,
            "@graph": [{"@id": "_:rev", "prov:wasDerivedFrom": "_:fs"}],
        }
    ]


def proposed_tie(workspace: Workspace) -> list[JsonValue]:
    return [
        {
            "@id": "_:s_tie",
            "prov:wasAttributedTo": SOFTWARE,
            "prov:wasDerivedFrom": [
                "_:s_def",
                "_:s_fs",
                quoted(workspace, FACT_SALE, "[Total Excluding Tax]  DECIMAL (18, 2) NOT NULL"),
            ],
            "@graph": [{"@id": "_:rev", "prov:wasDerivedFrom": "_:fs_tet"}],
        }
    ]


def lineage(workspace: Workspace) -> list[str]:
    return [label for row in meanings(answer(workspace, "revenue excluding tax", "meaning")) for label in row.lineage]


def open_questions(workspace: Workspace, kind: str) -> list[dict[str, JsonValue]]:
    topic_questions(workspace)
    shown = TypeAdapter(JsonValue).validate_python(
        [group.model_dump(mode="json") for group in described(workspace, surface(workspace, asked=True))]
    )
    return [entry for entry in walk(shown) if entry.get("kind") == kind and "questions" in entry]


def reply(workspace: Workspace, kind: str, state: str) -> None:
    match [entry.get("questions") for entry in open_questions(workspace, kind)]:
        case [[str() as question]]:
            Room(workspace).say(
                "Tove Arden",
                f"{kind} {state}",
                [
                    {
                        "@id": "_:reply",
                        "@type": "oa:Annotation",
                        "oa:motivatedBy": "oa:replying",
                        "oa:hasTarget": question,
                        "adms:status": f"atlas:statement-state/{state}",
                    }
                ],
            )
        case other:
            raise AssertionError(other)
