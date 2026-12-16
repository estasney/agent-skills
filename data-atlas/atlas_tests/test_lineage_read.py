from pathlib import Path

from pydantic import JsonValue

from data_atlas.answer import answer
from data_atlas.store import Workspace

from .people import Room, meanings
from .test_lineage import code, refs
from .test_lineage_nodes import asked_questions, field, same_names, shown, steps


def procedure(room: Room) -> None:
    uses: list[JsonValue] = [
        {
            "@id": f"_:{name}-use",
            "@type": "prov:Derivation",
            "prov:entity": f"_:{name}",
            "prov:hadActivity": "_:get-sale-updates",
        }
        for name in ["extended-price", "tax-amount"]
    ]
    code(
        room,
        "dw/GetSaleUpdates.sql",
        "CREATE PROCEDURE Integration.GetSaleUpdates AS SELECT il.ExtendedPrice - il.TaxAmount AS [Total Excluding Tax]"
        " FROM Sales.InvoiceLines il JOIN Sales.Invoices i WHERE i.ConfirmedDeliveryTime IS NOT NULL",
        [
            {
                "@id": "_:get-sale-updates",
                "@type": "prov:Activity",
                "rdfs:label": "Integration.GetSaleUpdates",
                "dct:description": "only invoices with a confirmed delivery",
                "prov:used": refs("extended-price", "tax-amount", "invoices"),
                "prov:qualifiedAssociation": {
                    "@id": "_:get-sale-updates-plan-use",
                    "@type": "prov:Association",
                    "prov:hadPlan": {
                        "@id": "_:get-sale-updates-plan",
                        "@type": "prov:Plan",
                        "prov:value": "il.ExtendedPrice - il.TaxAmount",
                    },
                },
            },
            {"@id": "_:invoices", "rdfs:label": "Sales.Invoices", "@type": "cr:RecordSet"},
            *field(
                "updates-total",
                "sale-updates",
                **{
                    "prov:wasDerivedFrom": refs("extended-price", "tax-amount"),
                    "prov:wasGeneratedBy": "_:get-sale-updates",
                    "prov:qualifiedDerivation": uses,
                },
            ),
            *field("extended-price", "invoice-lines"),
            *field("tax-amount", "invoice-lines"),
        ],
    )


def test_steps_name_table_field_and_activity(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    same_names(room)
    procedure(room)
    found = answer(room.workspace, "GetSaleUpdates result", "derivation")
    made = [row for row in steps(found) if "Extended Price" in " ".join(row.inputs)]
    assert made
    for row in made:
        assert "GetSaleUpdates result" in str(row.value)
        assert "Total Excluding Tax" in str(row.value)
        assert [given for given in row.inputs if "Sales.InvoiceLines" in given and "Extended Price" in given]
        assert row.model_dump().get("via") == "Integration.GetSaleUpdates"
        assert row.model_dump().get("description") == "only invoices with a confirmed delivery"
        assert row.logic == "il.ExtendedPrice - il.TaxAmount"


def test_chain_is_ordered_and_table_qualified(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    same_names(room)
    procedure(room)
    found = answer(room.workspace, "revenue excluding tax", "derivation")
    chain = [(str(row.value), row.inputs) for row in steps(found) if row.inputs]
    assert chain[0][0] == "revenue excluding tax"
    assert ["Fact.Sale" in given and "Total Excluding Tax" in given for given in chain[0][1]] == [True]
    assert "Fact.Sale" in chain[1][0]
    assert ["Integration.Sale_Staging" in given for given in chain[1][1]] == [True]
    lineage = [
        label for row in meanings(answer(room.workspace, "revenue excluding tax", "meaning")) for label in row.lineage
    ]
    assert [label for label in lineage if "Fact.Sale" in label and "Total Excluding Tax" in label]
    assert [label for label in lineage if "Integration.Sale_Staging" in label and "Total Excluding Tax" in label]


def test_gap_names_its_table_and_the_unlinked_candidate(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    same_names(room)
    procedure(room)
    for view in ["meaning", "derivation"]:
        found = answer(room.workspace, "revenue excluding tax", view)
        gaps = " ".join(found.missing)
        assert "Integration.Sale_Staging" in gaps, view
        told = " ".join([*found.missing, *found.questions])
        for name in ["GetSaleUpdates", "Sales.InvoiceLines", "Sales.Invoices"]:
            assert name in told, (view, name)
        assert "InvoiceLines" not in shown(found), view


def test_owner_confirms_a_candidate_as_a_link(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    same_names(room)
    procedure(room)
    answer(room.workspace, "revenue excluding tax", "meaning")
    room.say(
        "Owner",
        "Integration.Sale_Staging Total Excluding Tax is loaded from the GetSaleUpdates result",
        [
            *field("staging-total", "sale-staging", **{"prov:wasDerivedFrom": "_:updates-total"}),
            *field("updates-total", "sale-updates"),
        ],
    )
    found = answer(room.workspace, "revenue excluding tax", "derivation")
    assert "Extended Price" in shown(found)
    assert "Integration.Sale_Staging" not in " ".join(found.missing)


def test_many_candidates_raise_one_question(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    same_names(room)
    for number in range(6):
        room.say(
            "Devon Pike",
            f"Report{number} has a Total Excluding Tax column",
            [
                {
                    "@id": f"_:report{number}",
                    "rdfs:label": f"Report{number}",
                    "@type": "cr:RecordSet",
                    "cr:field": f"_:report{number}-total",
                },
                {"@id": f"_:report{number}-total", "rdfs:label": "Total Excluding Tax", "@type": "cr:Field"},
            ],
        )
    found = answer(room.workspace, "revenue excluding tax", "meaning")
    assert len(asked_questions(room, "staging-total")) == 1
    assert "Report" not in shown(found)
