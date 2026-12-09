from pathlib import Path

from fastmcp import Client

from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings
from tests.atlas_db import build_test_project, fill
from tests.conftest import ToolCaller, run
from tests.test_atlas_export import shop
from tests.test_atlas_track_tools import refusal


def test_each_atlas_tool_accepts_the_project(data_dir: Path) -> None:
    """
    Arrange: the MCP server over an in-memory client.
    Act: list the tools.
    Assert: the input schema of each atlas tool but atlas_locate, which finds the project, and atlas_copy, which
    copies the whole store, has the argument project, and those two have none.
    """

    async def arguments() -> dict[str, set[str]]:
        server = build_server(ServerSettings(data_dir=data_dir, vexicon_requirement="vexicon[mcp]==0.0.0"))
        async with Client(server) as client:
            return {tool.name: set(tool.input_schema.get("properties", {})) for tool in await client.list_tools()}

    listed = run(arguments())

    lacking = [
        name
        for name, names in listed.items()
        if name.startswith("atlas_") and name not in {"atlas_locate", "atlas_copy"} and "project" not in names
    ]
    assert lacking == []
    assert "project" not in listed["atlas_locate"] | listed["atlas_copy"]


def test_a_tool_that_reads_the_whole_atlas_answers_with_and_without_the_project(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an atlas of a small shop.
    Act: look up a dataset, run a query and read the gap report, each with the project and without it.
    Assert: each answer with the project equals the answer without it.
    """
    fill(data_dir, shop())
    project = build_test_project().id
    calls: list[tuple[str, dict[str, object]]] = [
        ("atlas_about", {"key": "dataset:crm/public/customer"}),
        ("atlas_concept", {"key": "concept:customer"}),
        ("atlas_query", {"sql": "select key from thing order by key", "parameters": {}}),
        ("atlas_export_gaps", {}),
        ("atlas_export", {"path": str(tmp_path / "atlas.zip")}),
    ]

    answers = [
        (call_tool(name, arguments), call_tool(name, {**arguments, "project": project})) for name, arguments in calls
    ]

    assert all(without == with_project for without, with_project in answers)
    assert "Unexpected keyword argument" not in "".join(text for pair in answers for text in pair)


def test_a_read_tool_refuses_a_project_that_the_store_does_not_know(
    data_dir: Path, tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: an atlas of a small shop.
    Act: call each read tool with a project id that the store does not know.
    Assert: each refuses with the message that a build tool gives for an unknown id.
    """
    fill(data_dir, shop())
    calls: list[tuple[str, dict[str, object]]] = [
        ("atlas_find", {"text": "customer"}),
        ("atlas_about", {"key": "dataset:crm/public/customer"}),
        ("atlas_upstream", {"key": "dataset:crm/public/customer"}),
        ("atlas_downstream", {"key": "dataset:crm/public/customer"}),
        ("atlas_rules", {"key": "dataset:crm/public/customer"}),
        ("atlas_concept", {"key": "concept:customer"}),
        ("atlas_concept_matches", {}),
        ("atlas_query", {"sql": "select key from thing", "parameters": {}}),
        ("atlas_schema", {}),
        ("atlas_export_gaps", {}),
        ("atlas_export", {"path": str(tmp_path / "atlas.zip")}),
    ]
    unknown = "No project bogus-123. Call atlas_locate with your working directory and pass the id it returns."

    answers = {name: refusal(call_tool, name, {**arguments, "project": "bogus-123"}) for name, arguments in calls}

    assert {name: answer for name, answer in answers.items() if answer != unknown} == {}
    assert refusal(call_tool, "atlas_tracked", {"project": "bogus-123"}) == unknown
