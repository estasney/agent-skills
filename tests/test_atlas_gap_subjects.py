from pathlib import Path

from tests.atlas_db import locate_project
from tests.atlas_payloads import Payload
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import task_id_of
from tests.test_atlas_open_forms import PRODUCT, claimed_extract, declare, found, planned_shop
from tests.test_atlas_open_lists import exported_entities


def gap_on(subject: str) -> Payload:
    return {"kind": "gap", "subject": subject, "missing": "derivation", "cause": "source unavailable"}


def test_a_gap_can_have_an_open_element_or_a_concept_as_its_subject(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop with its catalog planned, an open element and a concept that a person declared.
    Act: an extractor states a gap on the open element and a gap on the concept, and the atlas is exported.
    Assert: both gaps are accepted; the export passes validation, and each gap entity links to its subject, the
    concept by the link for a glossary type.
    """
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    planned_shop(call_tool, base, tmp_path)
    declare(
        call_tool,
        base,
        [
            {"kind": "open_element", "ref": PRODUCT},
            {"kind": "concept", "ref": "concept:customer", "definition": "A party that buys."},
        ],
    )
    task_id = task_id_of(claimed_extract(call_tool, base))

    accepted = call_tool(
        "atlas_submit_findings",
        {
            **base,
            "task_id": task_id,
            "findings": [
                found(gap_on(PRODUCT), 3, "where deleted_at is null"),
                found(gap_on("concept:customer"), 3, "where deleted_at is null"),
            ],
        },
    )
    entities = exported_entities(call_tool, tmp_path / "atlas.zip")

    assert accepted == "Accepted 2 new claims and 0 findings that the atlas held already. Task done."
    product_gap = entities[f"gap:{PRODUCT}#derivation/source_unavailable"].model_dump_json(by_alias=True)
    concept_gap = entities["gap:concept:customer#derivation/source_unavailable"].model_dump_json(by_alias=True)
    assert "dataatlas_gap_subject" in product_gap
    assert "dataatlas_gap_glossary_subject" in concept_gap
