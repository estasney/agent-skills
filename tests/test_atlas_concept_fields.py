import json
from pathlib import Path

from tests.atlas_db import locate_project
from tests.conftest import ToolCaller
from tests.test_atlas_concept_names import declare_concept
from tests.test_atlas_open_lists import ExportedEntity, exported_entities


def concept_terms(call_tool: ToolCaller, archive: Path) -> list[ExportedEntity]:
    return [
        entity
        for entity in exported_entities(call_tool, archive).values()
        if entity.model_extra is not None and entity.model_extra.get("typeName") == "AtlasGlossaryTerm"
    ]


def test_a_concept_declared_by_its_key_alone_is_exported(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a concept declared by its key form alone, with no name and no definition.
    Act: export the atlas.
    Assert: the export passes and holds one term for the concept, without a definition.
    """
    project = locate_project(call_tool, tmp_path)
    declare_concept(call_tool, project, {"kind": "concept", "ref": "concept:churn"})

    terms = concept_terms(call_tool, tmp_path / "atlas.zip")

    assert [term.attributes.get("longDescription") for term in terms] == [None]


def test_the_name_and_the_definition_of_a_concept_are_selected_apart(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a concept declared as 'Order Value' without a definition, then as 'order_value' with a definition.
    Act: look the concept up and export the atlas.
    Assert: both show the later name of the user and the one definition; the export keeps the older name in names
    and lists the claim that gives only that name as a conflict decided at the step decision.
    """
    project = locate_project(call_tool, tmp_path)
    declare_concept(call_tool, project, {"kind": "concept", "ref": "concept:Order Value"})
    declare_concept(
        call_tool, project, {"kind": "concept", "ref": "concept:order_value", "definition": "Sum of lines."}
    )

    about = call_tool("atlas_about", {"key": "concept:order-value"}).splitlines()
    terms = concept_terms(call_tool, tmp_path / "atlas.zip")
    not_exported = (tmp_path / "atlas.zip.not-exported.jsonl").read_text(encoding="utf-8")
    facts = [line.split(" | ")[0] for line in about]
    names = [fact for fact in facts if fact.startswith("declared concept:order-value named")]

    assert names[0] == "declared concept:order-value named 'order_value'"
    assert "declared concept:order-value: Sum of lines." in facts
    assert [
        (term.attributes.get("name"), term.attributes.get("longDescription"), term.custom_attributes.get("names"))
        for term in terms
    ] == [("order_value", "Sum of lines.", '["Order Value"]')]
    assert [
        (entry["kind"], entry["reason"], entry["step"])
        for entry in map(json.loads, not_exported.splitlines())
        if entry["kind"] == "concept"
    ] == [("concept", "conflict", "decision")]


def test_a_second_written_name_of_one_key_gets_a_note(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a concept declared as 'Maße'.
    Act: declare 'Masse', which has the same key form.
    Assert: the first result has no note; the second notes the key and both names.
    """
    project = locate_project(call_tool, tmp_path)

    first = declare_concept(call_tool, project, {"kind": "concept", "ref": "concept:Maße", "definition": "Dimensions."})
    second = declare_concept(call_tool, project, {"kind": "concept", "ref": "concept:Masse", "definition": "Mass."})

    assert (
        "note: concept:masse already holds the written name 'Maße'; this declaration writes 'Masse'. Both are one "
        "concept under the one key."
    ) in second.splitlines()
    assert "note:" not in first
