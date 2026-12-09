from pathlib import Path

from fastmcp import Client

from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings
from tests.atlas_db import build_test_project, fill
from tests.conftest import ToolCaller, run
from tests.test_atlas_export import shop


def test_each_atlas_tool_accepts_the_project(data_dir: Path) -> None:
    """
    Arrange: the MCP server over an in-memory client.
    Act: list the tools.
    Assert: the input schema of each atlas tool has the argument project.
    """

    async def arguments() -> dict[str, set[str]]:
        server = build_server(ServerSettings(data_dir=data_dir, vexicon_requirement="vexicon[mcp]==0.0.0"))
        async with Client(server) as client:
            return {tool.name: set(tool.input_schema.get("properties", {})) for tool in await client.list_tools()}

    listed = run(arguments())

    lacking = [name for name, names in listed.items() if name.startswith("atlas_") and "project" not in names]
    assert lacking == []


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
