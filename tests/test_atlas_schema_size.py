import json
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest
from fastmcp import Client
from mcp.types import Tool

from agent_skills_mcp.atlas.units import numbered_lines
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings
from tests.atlas_db import locate_project, plan_all
from tests.atlas_payloads import Payload, dataset, field
from tests.conftest import run

type ToolCaller = Callable[[str, Mapping[str, object]], str]


def listed_tools(data_dir: Path) -> dict[str, Tool]:
    async def tools() -> list[Tool]:
        server = build_server(ServerSettings(data_dir=data_dir, vexicon_requirement="vexicon[mcp]==0.0.0"))
        async with Client(server) as client:
            return await client.list_tools()

    return {tool.name: tool for tool in run(tools())}


def definition_size(tool: Tool) -> int:
    """The characters of the tool definition as a client receives it."""
    return len(json.dumps(tool.model_dump(mode="json", exclude_none=True)))


def shop_rows() -> str:
    """A table and a view of it, whose definition becomes an extract task."""
    rows: list[Payload] = [
        dataset("shop", "crm", "customer"),
        field("shop", "crm", "customer", "id"),
        {**dataset("shop", "crm", "active_customer"), "definition": "select id\nfrom crm.customer"},
        field("shop", "crm", "active_customer", "id"),
    ]
    return "\n".join(json.dumps(row) for row in rows) + "\n"


def task_id_of(claimed: str) -> int:
    """The id in the first line of a claim-task result, which starts with `task <id>:`."""
    return int(claimed.removeprefix("task ").split(":", 1)[0])


@pytest.mark.parametrize(
    ("name", "bound"),
    [
        # Grew by the category, concept category, abbreviation and usage findings and six concept relation kinds,
        # then by the system kind with its product, owner, primary key, foreign key, index and classification
        # assignment findings, then by the person role finding. Measured again when the transformation, the concept
        # relation, the system kind and the cause became open lists, and when they took a name in plain words. Grew by
        # the open element, open field value and open relation findings, which hold each fact that no known type fits,
        # and when an open statement took an element of any kind and an open element its name as written. Grew by the
        # nullability and the default value of a field, which a worker stated before as a rule scope per column and
        # an open field value. Grew by the home of an open element and by an open element as an input of a formula,
        # which a routine parameter needs.
        # Grew by the system, codebase, concept, glossary, classification and person declarations and the concept
        # glossary statement, which a build without a person needs.
        # Grew by the concept relation kind distinct_from, which the matcher states.
        # Grew by the speaker of a finding, which names who says a transcript passage now that no parser guesses it.
        # Grew by lines_without_concept, the answer of a rendering for each field line that stores no declared
        # concept, which the server checks in place of a sentence of the extractor.
        pytest.param("atlas_submit_findings", 17_532, id="findings"),
        # Grew by the glossary, category, concept glossary, concept category, abbreviation and usage statements,
        # then by the classification, system kind with its product, owner, primary key, foreign key, index and
        # classification assignment statements, then by the person, person role and authority statements. Measured
        # again when the concept relation and the system kind became open lists, and when they took a name in plain
        # words and the tool recorded each statement that parses. Grew by the open element, open field value and open
        # relation statements, and when an open statement took an element of any kind and an open element its name
        # as written. Grew when a concept took an optional definition and its name as written, so that a person can
        # name a concept without a definition and in their own spelling.
        # Grew by the nullability and the default value of a field.
        # Grew by the home of an open element and by an open element as an input of a formula.
        # Grew by the same-as statement, which merges one element into another, and by the sentence that names it.
        # Grew by the concept relation kind distinct_from.
        # Grew by the part declaration, which gives a part of a codebase its path prefixes.
        pytest.param("atlas_declare", 15_260, id="declarations"),
        pytest.param("atlas_submit_judgments", 2_100, id="judgments"),
        pytest.param("atlas_record_verdicts", 2_100, id="verdicts"),
        pytest.param("atlas_submit_matches", 2_200, id="matches"),
        pytest.param("atlas_query", 1_200, id="query"),
    ],
)
def test_submission_tool_definition_stays_small(data_dir: Path, name: str, bound: int) -> None:
    """
    Arrange: the MCP server over an in-memory client.
    Act: list the tools and measure the definition of one submission tool, or of the query tool with its
    parameters.
    Assert: the definition stays within its bound, because each agent that uses the tool pays for it on each start.
    The findings bound is the definition's size when its wording was last cut: growth must be argued, not absorbed.
    """
    tool = listed_tools(data_dir)[name]

    assert definition_size(tool) <= bound


def test_tool_schema_shows_each_reference_as_its_key(data_dir: Path) -> None:
    """
    Arrange: the MCP server over an in-memory client.
    Act: list the tools and read the input schemas of the submission tools.
    Assert: a reference is a string that names its key form, without a pattern, because the server parses each key,
    and no schema holds a property of a reference object. The one property named `home` is the home of an open
    element, a key.
    """
    tools = listed_tools(data_dir)

    schemas = json.dumps([tools[name].input_schema for name in ("atlas_submit_findings", "atlas_declare")])

    assert '"source": {"description": "A dataset or field key.", "type": "string"}' in schemas
    assert '"pattern"' not in schemas
    assert not any(f'"{name}": {{' in schemas for name in ("path", "system", "codebase", "field"))
    assert set(re.findall(r'"home": \{[^{}]*\}', schemas)) == {
        '"home": {"description": "The system, namespace, dataset, process or open element that holds it.", '
        '"type": "string"}'
    }
    assert schemas.count('"home": {') == schemas.count(
        '"home": {"description": "The system, namespace, dataset, process or open element that holds it'
    )


def test_submission_with_keys_is_accepted_and_reproduced_by_objects(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas with the system shop declared and its catalog imported, and an extract task claimed.
    Act: submit a derivation written with keys, then review the unit with the same derivation written as objects.
    Assert: the submission is accepted, and the review upholds its claim and counts its finding as one that the
    atlas held, because both forms are one statement.
    """
    rows = tmp_path / "shop.jsonl"
    rows.write_text(shop_rows(), encoding="utf-8")
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [{"kind": "system", "ref": "system:shop"}],
            "origin": "the user",
            "content": "shop is our web shop database.",
            "agent": "claude",
            "model": "opus",
        },
    )
    call_tool("atlas_import_catalog", {**base, "rows_file": str(rows)})
    plan_all(call_tool, base)

    def identity(target: object, source: object) -> Sequence[Mapping[str, object]]:
        statement = {"kind": "derivation", "target": target, "source": source, "transformation": "identity"}
        return [{"statement": statement, "first_line": 1, "last_line": 1, "quote": "select id"}]

    extract = call_tool(
        "atlas_claim_task", {**base, "kind": "extract", "batch": "all", "agent": "atlas-extractor", "model": "haiku"}
    )
    accepted = call_tool(
        "atlas_submit_findings",
        {
            **base,
            "task_id": task_id_of(extract),
            "findings": identity("field:shop/crm/active_customer/id", "field:shop/crm/customer/id"),
        },
    )
    call_tool("atlas_plan_reviews", base)
    review = call_tool(
        "atlas_claim_task", {**base, "kind": "review", "batch": "all", "agent": "atlas-verifier", "model": "opus"}
    )
    reviewed = call_tool(
        "atlas_submit_findings",
        {
            **base,
            "task_id": task_id_of(review),
            "findings": identity(field("shop", "crm", "active_customer", "id"), field("shop", "crm", "customer", "id")),
        },
    )

    assert accepted == "Accepted 1 new claim and 0 findings that the atlas held already. Task done."
    assert numbered_lines(reviewed) == [
        "Upheld 1 claim and added 0. The atlas held 1 finding of yours already. Task done."
    ]
