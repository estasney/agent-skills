from pathlib import Path

from agent_skills_mcp.atlas.claims import Claim, Person, Reason, Rejected
from tests.atlas_db import fill
from tests.atlas_payloads import Payload, concept, system
from tests.conftest import ToolCaller
from tests.test_atlas_export import moment
from tests.test_atlas_merges import same_as, stated
from tests.test_atlas_open_lists import exported_entities

ORDER = "concept:order"


def named_concept(name: str, written: str) -> Payload:
    return {"kind": "concept", "ref": concept(name), "name": written}


def rejected_by_user(claim: Claim) -> Rejected:
    person = Person(kind="person", name="ann")
    return Rejected(outcome="rejected", claim=claim.id, producer=person, recorded=moment(5), reason=Reason.not_stated)


def found_keys(call_tool: ToolCaller, text: str) -> list[str]:
    """The key at the head of each line that atlas_find returns."""
    return [line.split(" ", 1)[0] for line in call_tool("atlas_find", {"text": text}).splitlines()]


def renamed_order() -> tuple[Claim, Claim]:
    """A source declares the concept order with the name Order; the user gives it the name Purchase order."""
    return (
        stated(named_concept("order", "Order")),
        stated(named_concept("order", "Purchase order"), minutes=1, origin="user"),
    )


def merged_purchase() -> list[Claim]:
    """
    A source declares purchase as Purchase; the user merges purchase into order and gives order the written name of
    purchase.
    """
    return [
        stated(named_concept("purchase", "Purchase")),
        stated(same_as(concept("purchase"), concept("order")), minutes=1, origin="user"),
        stated(named_concept("order", "Purchase"), minutes=2, origin="user"),
    ]


def test_a_concept_is_found_by_the_name_of_the_user_and_by_the_earlier_written_name(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a source declares the concept order as Order; the user declares it as Purchase order.
    Act: find purchase order, then order.
    Assert: each search finds the concept order.
    """
    fill(data_dir, renamed_order())

    assert (ORDER in found_keys(call_tool, "purchase order"), ORDER in found_keys(call_tool, "order")) == (True, True)


def test_the_term_has_the_name_of_the_user_and_keeps_the_earlier_written_name(
    data_dir: Path, call_tool: ToolCaller, tmp_path: Path
) -> None:
    """
    Arrange: a source declares the concept order as Order; the user declares it as Purchase order.
    Act: export the atlas.
    Assert: the term keeps its qualified name, has the name of the user and holds Order in its names.
    """
    fill(data_dir, renamed_order())

    term = exported_entities(call_tool, tmp_path / "atlas.zip")[ORDER]

    assert (term.attributes["qualifiedName"], term.attributes["name"], term.custom_attributes.get("names")) == (
        ORDER,
        "Purchase order",
        '["Order"]',
    )


def test_a_concept_without_another_name_has_no_names(data_dir: Path, call_tool: ToolCaller, tmp_path: Path) -> None:
    """
    Arrange: one declaration of the concept order, as Order.
    Act: export the atlas.
    Assert: the term has the name Order and no names key.
    """
    fill(data_dir, [stated(named_concept("order", "Order"))])

    term = exported_entities(call_tool, tmp_path / "atlas.zip")[ORDER]

    assert (term.attributes["name"], "names" in term.custom_attributes) == ("Order", False)


def test_a_name_statement_equal_to_the_name_of_the_entity_is_not_in_names(
    data_dir: Path, call_tool: ToolCaller, tmp_path: Path
) -> None:
    """
    Arrange: the concept order, as Order, with the name statements Order and Sale.
    Act: export the atlas.
    Assert: the names hold Sale and not Order.
    """
    fill(
        data_dir,
        [
            stated(named_concept("order", "Order")),
            stated({"kind": "name", "subject": concept("order"), "name": "Order"}),
            stated({"kind": "name", "subject": concept("order"), "name": "Sale"}),
        ],
    )

    term = exported_entities(call_tool, tmp_path / "atlas.zip")[ORDER]

    assert term.custom_attributes.get("names") == '["Sale"]'


def test_a_rejected_declaration_of_the_user_takes_its_written_name_away(
    data_dir: Path, call_tool: ToolCaller, tmp_path: Path
) -> None:
    """
    Arrange: a source declares the concept order as Order; the user declares it as Purchase order, then rejects that
    claim.
    Act: find purchase order, and export the atlas.
    Assert: the search does not find the concept; the term has the name Order and no names key.
    """
    source, user = renamed_order()
    fill(data_dir, [source, user], [rejected_by_user(user)])

    keys = found_keys(call_tool, "purchase order")
    term = exported_entities(call_tool, tmp_path / "atlas.zip")[ORDER]

    assert (ORDER in keys, term.attributes["name"], "names" in term.custom_attributes) == (False, "Order", False)


def test_a_merged_concept_takes_the_name_that_the_user_selects_and_keeps_its_earlier_name(
    data_dir: Path, call_tool: ToolCaller, tmp_path: Path
) -> None:
    """
    Arrange: order as Order and purchase as Purchase; the user merges purchase into order and names order Purchase.
    Act: export the atlas.
    Assert: the term order has the name Purchase, and its names hold Order and not Purchase.
    """
    fill(data_dir, [stated(named_concept("order", "Order")), *merged_purchase()])

    term = exported_entities(call_tool, tmp_path / "atlas.zip")[ORDER]

    assert (term.attributes["name"], term.custom_attributes.get("names")) == ("Purchase", '["Order"]')


def test_the_term_keeps_its_qualified_name_and_guid_through_a_change_of_name_and_a_merge(
    data_dir: Path, call_tool: ToolCaller, tmp_path: Path
) -> None:
    """
    Arrange: the concept order as Order.
    Act: export; then the user names it Purchase order and export; then the user merges purchase into it and names
    it Purchase, and export.
    Assert: the qualified name and the guid of the term are the same in the three exports; each export has the latest
    name that the user gives.
    """
    source, user = renamed_order()
    fill(data_dir, [source])
    first = exported_entities(call_tool, tmp_path / "first.zip")[ORDER]
    fill(data_dir, [user])
    renamed = exported_entities(call_tool, tmp_path / "renamed.zip")[ORDER]
    fill(data_dir, merged_purchase())
    merged = exported_entities(call_tool, tmp_path / "merged.zip")[ORDER]

    identities = {
        (term.attributes["qualifiedName"], term.model_dump(by_alias=True)["guid"]) for term in (first, renamed, merged)
    }
    assert (len(identities), renamed.attributes["name"], merged.attributes["name"]) == (1, "Purchase order", "Purchase")


def test_an_open_element_declared_with_two_names_is_found_by_each(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the open element report:monthly_sales, declared as Monthly sales and as Revenue by month.
    Act: find each name.
    Assert: each search finds the element.
    """
    fill(
        data_dir,
        [
            stated({"kind": "open_element", "ref": "report:monthly sales", "name": "Monthly sales"}),
            stated(
                {"kind": "open_element", "ref": "report:monthly sales", "name": "Revenue by month"},
                minutes=1,
                origin="user",
            ),
        ],
    )

    found = ["report:monthly_sales" in found_keys(call_tool, text) for text in ("monthly sales", "revenue by month")]
    assert found == [True, True]


def test_a_system_takes_the_name_of_the_user_and_keeps_the_written_name_of_the_source(
    data_dir: Path, call_tool: ToolCaller, tmp_path: Path
) -> None:
    """
    Arrange: a source declares the system Sales DB; the user declares it as Sales warehouse.
    Act: export the atlas.
    Assert: the entity has the name Sales warehouse, and its names hold Sales DB.
    """
    fill(
        data_dir,
        [
            stated({"kind": "system", "ref": system("Sales DB")}),
            stated({"kind": "system", "ref": system("Sales DB"), "name": "Sales warehouse"}, minutes=1, origin="user"),
        ],
    )

    entity = exported_entities(call_tool, tmp_path / "atlas.zip")["system:sales-db"]

    assert (entity.attributes["name"], entity.custom_attributes.get("names")) == ("Sales warehouse", '["Sales DB"]')
