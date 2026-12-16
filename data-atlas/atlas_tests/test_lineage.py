import gc
from pathlib import Path

from pydantic import JsonValue

from data_atlas import questions
from data_atlas.answer import Answer, Step, answer
from data_atlas.store import Workspace

from .people import Room, key, meanings


def node(label: str, **more: JsonValue) -> dict[str, JsonValue]:
    return {"@id": f"_:{key(label)}", "rdfs:label": label, **more}


def ref(label: str) -> str:
    return f"_:{key(label)}"


def code(room: Room, name: str, text: str, graph: list[dict[str, JsonValue]]) -> None:
    room.count += 1
    items: list[JsonValue] = [*graph]
    room.cite(room.file(name, text, "code"), text, items)


def refs(*labels: str) -> JsonValue:
    found: list[JsonValue] = [ref(label) for label in labels]
    return found


def orders(room: Room) -> None:
    code(
        room,
        "dw/MigrateStagedOrderData.sql",
        "INSERT INTO Fact.[Order] SELECT * FROM Integration.Order_Staging",
        [node("Fact.Order", **{"prov:wasDerivedFrom": ref("Integration.Order_Staging")})],
    )
    code(
        room,
        "dw/GetOrderUpdates.sql",
        "CREATE PROCEDURE Integration.GetOrderUpdates AS SELECT FROM Sales.Orders JOIN Sales.OrderLines",
        [
            node(
                "GetOrderUpdates", **{"@type": "prov:Activity", "prov:used": refs("Sales.Orders", "Sales.OrderLines")}
            ),
            node("Integration.Order_Staging", **{"prov:wasGeneratedBy": ref("GetOrderUpdates")}),
            node("Sales.Orders"),
            node("Sales.OrderLines"),
        ],
    )
    code(
        room,
        "oltp/Sales.Orders.sql",
        "INSERT INTO Sales.Orders SELECT FROM Website.Carts",
        [node("Sales.Orders", **{"prov:wasDerivedFrom": ref("Website.Carts")}), node("Website.Carts")],
    )
    room.say(
        "Mira Sandoval",
        "order value is the value of orders placed, from Fact.Order",
        [
            node(
                "order value",
                **{"skos:definition": "value of orders placed", "prov:wasDerivedFrom": ref("Fact.Order")},
            ),
            node("Fact.Order"),
        ],
    )


def sales(room: Room) -> None:
    room.say(
        "Devon Pike",
        "Fact.Sale is loaded from Integration.Sale_Staging",
        [
            node("Fact.Sale", **{"prov:wasDerivedFrom": ref("Integration.Sale_Staging")}),
            node("Integration.Sale_Staging"),
        ],
    )


def asked(room: Room, subject: str) -> Answer:
    return answer(room.workspace, subject, "derivation")


def pairs(found: Answer) -> set[tuple[str, str]]:
    return {(str(row.value), given) for row in found.rows if isinstance(row, Step) for given in row.inputs}


def origin_questions(room: Room, label: str) -> int:
    return sum(len(group.questions) for group in questions.groups(room.workspace) if label in group.labels)


def test_chain_of_three_steps_from_the_table(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    orders(room)
    found = asked(room, "Fact.Order")
    assert {
        ("Fact.Order", "Integration.Order_Staging"),
        ("Integration.Order_Staging", "Sales.Orders"),
        ("Integration.Order_Staging", "Sales.OrderLines"),
        ("Sales.Orders", "Website.Carts"),
    } <= pairs(found)
    assert found.missing == []


def test_code_inputs_are_leaves_with_no_question(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    orders(room)
    asked(room, "Fact.Order")
    assert [label for label in ["Website.Carts", "Sales.OrderLines"] if origin_questions(room, label)] == []


def test_derivation_on_a_procedure_shows_its_sources(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    orders(room)
    shown = " ".join(
        given
        for row in asked(room, "GetOrderUpdates").rows
        if isinstance(row, Step)
        for given in [str(row.value), *row.inputs]
    )
    assert "Sales.Orders" in shown
    assert "Sales.OrderLines" in shown


def test_meaning_leads_to_table_and_code(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    orders(room)
    rows = meanings(room.ask("order value"))
    assert rows
    lineage = {label for row in rows for label in row.lineage}
    assert {"Fact.Order", "Integration.Order_Staging", "Sales.Orders"} <= lineage


def test_missing_step_shows_partial_chain_gap_and_one_question(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    sales(room)
    found = asked(room, "Fact.Sale")
    assert ("Fact.Sale", "Integration.Sale_Staging") in pairs(found)
    assert [gap for gap in found.missing if "Integration.Sale_Staging" in gap]
    asked(room, "Fact.Sale")
    asked(room, "Integration.Sale_Staging")
    assert origin_questions(room, "Integration.Sale_Staging") == 1


def test_new_source_for_a_leaf_extends_the_chain(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    sales(room)
    asked(room, "Fact.Sale")
    code(
        room,
        "dw/GetSaleUpdates.sql",
        "CREATE PROCEDURE Integration.GetSaleUpdates AS SELECT FROM Sales.Invoices",
        [
            node("GetSaleUpdates", **{"@type": "prov:Activity", "prov:used": ref("Sales.Invoices")}),
            node("Integration.Sale_Staging", **{"prov:wasGeneratedBy": ref("GetSaleUpdates")}),
            node("Sales.Invoices"),
        ],
    )
    found = asked(room, "Fact.Sale")
    assert ("Integration.Sale_Staging", "Sales.Invoices") in pairs(found)
    assert [gap for gap in found.missing if "Integration.Sale_Staging" in gap] == []


def test_loop_ends_and_shows_each_step_once(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    code(
        room,
        "dw/loop.sql",
        "Stock.A is rebuilt from Stock.B, and Stock.B from Stock.A",
        [
            node("Stock.A", **{"prov:wasDerivedFrom": ref("Stock.B")}),
            node("Stock.B", **{"prov:wasDerivedFrom": ref("Stock.A")}),
        ],
    )
    steps = [(str(row.value), tuple(row.inputs)) for row in asked(room, "Stock.A").rows if isinstance(row, Step)]
    assert sorted(steps) == [("Stock.A", ("Stock.B",)), ("Stock.B", ("Stock.A",))]


def test_table_steps_on_its_fields(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    code(
        room,
        "dw/GetMovementUpdates.sql",
        "Fact.Movement.Quantity comes from Warehouse.StockItemTransactions.Quantity",
        [
            node("Fact.Movement", **{"@type": "cr:RecordSet", "cr:field": ref("Fact.Movement.Quantity")}),
            node(
                "Fact.Movement.Quantity",
                **{"@type": "cr:Field", "prov:wasDerivedFrom": ref("Warehouse.StockItemTransactions.Quantity")},
            ),
            node("Warehouse.StockItemTransactions.Quantity"),
        ],
    )
    gc.collect()
    found = asked(room, "Fact.Movement")
    assert ("Fact.Movement.Quantity", "Warehouse.StockItemTransactions.Quantity") in pairs(found)
