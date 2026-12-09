from pathlib import Path

import pytest

from agent_skills_mcp.atlas.refs import key_of, parse_key
from tests.atlas_db import locate_project
from tests.conftest import ToolCaller


@pytest.mark.parametrize(
    "written", ["concept:Order Value", "concept:order_value", "concept:ORDER-VALUE", "concept:order-value"]
)
def test_a_concept_name_with_blanks_or_capitals_is_put_in_its_key_form(written: str) -> None:
    """
    Arrange: a concept key written with blanks, capitals, '_' or in its key form.
    Act: parse it and print its key.
    Assert: each gives the key form, and the key form parses to itself.
    """
    key = key_of(parse_key(written))

    assert key == "concept:order-value"
    assert key_of(parse_key(key)) == key


def test_a_concept_name_of_another_script_keeps_its_letters() -> None:
    """
    Arrange: a concept name in another script, with a '/' inside it.
    Act: parse it and print its key.
    Assert: the letters stay, case folded as Unicode folds them, and the '/' is escaped, so the key parses to itself.
    """
    key = key_of(parse_key("concept:Umsatz/Kunde Größe"))

    assert key == "concept:umsatz%2Fkunde-grösse"
    assert key_of(parse_key(key)) == key


def declare_concept(call_tool: ToolCaller, project: str, statement: dict[str, object]) -> str:
    return call_tool(
        "atlas_declare",
        {
            "project": project,
            "statements": [statement],
            "origin": "user",
            "content": "Order value is what we track.",
            "agent": "claude",
            "model": "opus",
        },
    )


def test_a_concept_named_with_blanks_and_without_a_definition_is_recorded_and_keeps_its_name(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a project.
    Act: a person declares the concept 'Order Value' by that name, with no definition and no name statement, then
    the concept is looked up by its key form.
    Assert: the declaration is recorded under the key form; the lookups name it as written and say that its
    definition is not known; the list of tracked things says the same.
    """
    project = locate_project(call_tool, tmp_path)

    declared = declare_concept(call_tool, project, {"kind": "concept", "ref": "concept:Order Value"})
    about = call_tool("atlas_about", {"key": "concept:order-value"})
    concept = call_tool("atlas_concept", {"key": "concept:Order Value"})
    tracked = call_tool("atlas_tracked", {"project": project})
    things = call_tool(
        "atlas_query", {"sql": "select key, name from thing where kind = :kind", "parameters": {"kind": "concept"}}
    )

    assert declared == "Recorded 1 claims."
    assert "declared concept:order-value named 'Order Value': definition not known" in about
    assert "definition not known" in concept
    assert "concept:order-value: definition not known" in tracked
    assert "concept:order-value | Order Value" in things


def test_a_concept_declared_in_its_key_form_keeps_the_key_name_and_its_definition(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: a project.
    Act: a person declares a concept by its key form, with a definition.
    Assert: the declaration gives no name of its own, and the lookup shows the definition.
    """
    project = locate_project(call_tool, tmp_path)

    declare_concept(
        call_tool, project, {"kind": "concept", "ref": "concept:order-value", "definition": "The sum of an order."}
    )
    about = call_tool("atlas_about", {"key": "concept:order-value"})

    assert "declared concept:order-value: The sum of an order." in about


def test_a_concept_without_a_definition_can_be_matched(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a project with the concept 'Order Value', declared without a definition.
    Act: match a proposal named 'order value' that gives no definition.
    Assert: the declared concept is a candidate, and its line says it has no definition.
    """
    project = locate_project(call_tool, tmp_path)
    declare_concept(call_tool, project, {"kind": "concept", "ref": "concept:Order Value"})

    matches = call_tool("atlas_concept_matches", {"proposals": [{"name": "order value"}]})

    assert "concept:order-value | no definition | name" in matches
