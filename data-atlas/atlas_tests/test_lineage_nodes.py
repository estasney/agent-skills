from pathlib import Path

from pydantic import JsonValue

from data_atlas import questions
from data_atlas.answer import Answer, Step, answer
from data_atlas.store import Workspace

from .people import Room, meanings
from .test_lineage import code, refs


def field(name: str, table: str, **more: JsonValue) -> list[dict[str, JsonValue]]:
    tables = {
        "fact-sale": "Fact.Sale",
        "sale-staging": "Integration.Sale_Staging",
        "sale-updates": "GetSaleUpdates result",
        "invoice-lines": "Sales.InvoiceLines",
    }
    fields = {"extended-price": "Extended Price", "tax-amount": "Tax Amount"}
    return [
        {"@id": f"_:{table}", "rdfs:label": tables[table], "@type": "cr:RecordSet", "cr:field": f"_:{name}"},
        {"@id": f"_:{name}", "rdfs:label": fields.get(name, "Total Excluding Tax"), "@type": "cr:Field", **more},
    ]


def same_names(room: Room) -> None:
    room.say(
        "Devon Pike",
        "Fact.Sale Total Excluding Tax is loaded from Integration.Sale_Staging",
        [
            *field("fact-total", "fact-sale", **{"prov:wasDerivedFrom": "_:staging-total"}),
            *field("staging-total", "sale-staging"),
        ],
    )
    code(
        room,
        "dw/GetSaleUpdates.sql",
        "CREATE PROCEDURE Integration.GetSaleUpdates AS SELECT il.ExtendedPrice - il.TaxAmount AS [Total Excluding Tax]"
        " FROM Sales.InvoiceLines il",
        [
            {
                "@id": "_:get-sale-updates",
                "@type": "prov:Activity",
                "rdfs:label": "Integration.GetSaleUpdates",
                "prov:used": refs("extended-price", "tax-amount"),
            },
            *field(
                "updates-total",
                "sale-updates",
                **{
                    "prov:wasDerivedFrom": refs("extended-price", "tax-amount"),
                    "prov:wasGeneratedBy": "_:get-sale-updates",
                },
            ),
            *field("extended-price", "invoice-lines"),
            *field("tax-amount", "invoice-lines"),
        ],
    )
    room.say(
        "Tomas Reyes",
        "revenue excluding tax is invoiced line totals before tax, the Fact.Sale Total Excluding Tax column",
        [
            {
                "@id": "_:revenue-excluding-tax",
                "rdfs:label": "revenue excluding tax",
                "skos:definition": "invoiced line totals before tax",
                "prov:wasDerivedFrom": "_:fact-total",
            },
            *field("fact-total", "fact-sale"),
        ],
    )


def steps(found: Answer) -> list[Step]:
    return [row for row in found.rows if isinstance(row, Step)]


def shown(found: Answer) -> str:
    return " ".join(
        [
            *(text for row in steps(found) for text in [str(row.value), *row.inputs]),
            *(label for row in meanings(found) for label in row.lineage),
        ]
    )


def asked_questions(room: Room, name: str) -> list[str]:
    subject = room.labels[f"_:{name}"]
    return [ask for group in questions.groups(room.workspace) if group.subject == subject for ask in group.questions]


def test_shared_field_name_is_a_break_not_a_link(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    same_names(room)
    for view in ["derivation", "meaning"]:
        found = answer(room.workspace, "revenue excluding tax", view)
        assert "Extended Price" not in shown(found), view
        assert "Tax Amount" not in shown(found), view
        assert "InvoiceLines" not in shown(found), view


def test_chain_follows_the_stored_link(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    same_names(room)
    found = answer(room.workspace, "revenue excluding tax", "derivation")
    assert "revenue excluding tax" in [row.value for row in steps(found)]
    assert len([row for row in steps(found) if row.inputs]) == 2


def test_gap_above_staging_shows_on_the_meaning(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    same_names(room)
    for view in ["meaning", "derivation"]:
        found = answer(room.workspace, "revenue excluding tax", view)
        assert found.missing, view
        assert found.questions, view
    assert len(asked_questions(room, "staging-total")) == 1
    assert asked_questions(room, "fact-total") == []
    assert asked_questions(room, "updates-total") == []


def test_asking_staging_raises_the_same_one_question(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    same_names(room)
    answer(room.workspace, "revenue excluding tax", "meaning")
    first = asked_questions(room, "staging-total")
    answer(room.workspace, "Integration.Sale_Staging", "derivation")
    answer(room.workspace, "revenue excluding tax", "derivation")
    assert asked_questions(room, "staging-total") == first
    assert len(first) == 1


def test_updates_field_keeps_its_own_chain(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    same_names(room)
    found = answer(room.workspace, "GetSaleUpdates result", "derivation")
    inputs = " ".join(given for row in steps(found) for given in row.inputs)
    assert "Extended Price" in inputs
    assert "Tax Amount" in inputs
    assert asked_questions(room, "updates-total") == []


def test_candidates_never_count_downstream(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    same_names(room)
    found = answer(room.workspace, "Sales.InvoiceLines", "impact")
    reached = " ".join(text for row in steps(found) for text in [str(row.value), *row.inputs])
    assert "Fact.Sale" not in reached
    assert "Integration.Sale_Staging" not in reached
    assert "revenue excluding tax" not in reached
