from pathlib import Path

from tests.atlas_db import build_test_project, fill
from tests.conftest import ToolCaller
from tests.test_atlas_export import from_user, read_in, shop

PRODUCT = "data_product:customer_360"


def declared_by_a_person_and_an_agent(data_dir: Path) -> tuple[str, str]:
    """The shop, and one open element that a person declares first and an agent declares from a document."""
    by_user = from_user({"kind": "open_element", "ref": PRODUCT})
    by_agent = read_in({"kind": "open_element", "ref": PRODUCT}, "docs/products.md")
    fill(data_dir, [*shop(), by_user, by_agent])
    return by_user.id, by_agent.id


def test_an_open_element_stays_declared_while_another_declaration_is_in_force(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an open element that a person and an agent declare, the person's claim holding its thing row.
    Act: a person rejects the claim that holds the row, then declares an open field value of the element.
    Assert: the thing row is built again from the agent's claim, the field value is recorded, and the lookup finds
    the element.
    """
    by_user, _ = declared_by_a_person_and_an_agent(data_dir)
    project = build_test_project().id

    call_tool(
        "atlas_record_verdicts",
        {
            "project": project,
            "judgments": [{"outcome": "rejected", "claim": by_user, "reason": "not_stated"}],
            "person": "ann",
        },
    )
    declared = call_tool(
        "atlas_declare",
        {
            "project": project,
            "statements": [{"kind": "open_field", "element": PRODUCT, "field_name": "owner team", "value": "growth"}],
            "origin": "user",
            "content": "Customer 360 belongs to the growth team.",
            "agent": "claude",
            "model": "opus",
        },
    )
    things = call_tool("atlas_query", {"sql": "select key from thing order by 1"})
    about = call_tool("atlas_about", {"key": PRODUCT})

    assert PRODUCT in things.splitlines()
    assert declared == "Recorded 1 claims."
    assert "owner_team: growth" in about
