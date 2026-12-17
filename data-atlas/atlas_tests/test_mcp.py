import asyncio
import json
from pathlib import Path

from fastmcp import Client
from fastmcp.client.client import CallToolResult
from pydantic import JsonValue

from data_atlas.mcp import server

from .corpus import load_cases
from .replay import Read, Write, load_replay


def names() -> set[str]:
    return {
        "read_source",
        "read_words",
        "offer_sources",
        "record_meaning",
        "record_thing",
        "record_link",
        "comment",
        "ask",
        "find",
        "report",
        "questions",
        "settings",
        "export",
        "inventory_list",
        "inventory_tag",
        "highlight_next",
        "highlight_kind",
    }


def content(result: CallToolResult) -> dict[str, JsonValue]:
    match result.structured_content:
        case dict() as found:
            return found
        case _:
            return {}


def listed_of(value: JsonValue) -> list[JsonValue]:
    match value:
        case list() as found:
            return found
        case _:
            return []


def test_server_lists_every_tool() -> None:
    async def listed() -> set[str]:
        async with Client(server()) as client:
            return {tool.name for tool in await client.list_tools()}

    assert asyncio.run(listed()) == names()


def test_case_runs_through_the_tools(tmp_path: Path) -> None:
    loaded = load_cases()["citation-chain"]
    replay = load_replay(loaded)
    assert replay is not None
    workspace = str(tmp_path / "workspace")

    async def ran() -> tuple[list[str], dict[str, JsonValue]]:
        versions: dict[str, str] = {}
        outcomes: list[str] = []
        async with Client(server()) as client:
            for step in replay.steps:
                match step:
                    case Read(read=path):
                        kind = next(source.kind for source in loaded.case.sources if source.path == path)
                        added = await client.call_tool(
                            "read_source",
                            {"workspace": workspace, "path": str(loaded.root / path), "kind": kind, "identifier": path},
                        )
                        versions[path] = str(content(added).get("source"))
                    case Write():
                        written = await client.call_tool(
                            "record_meaning",
                            {
                                "workspace": workspace,
                                "forms": [
                                    {
                                        "source": "sources/standup-2026-11-04.vtt",
                                        "quote": "churn means no order in 60 days",
                                        "said_by": "Ana",
                                        "cites": ["sources/finance-wiki-churn.md"],
                                        "primary": "sources/customer-policy-v3.txt",
                                        "term": "churn",
                                        "says": "definition",
                                    }
                                ],
                            },
                        )
                        outcomes += [
                            str(graph.get("outcome"))
                            for graph in listed_of(content(written).get("graphs"))
                            if isinstance(graph, dict)
                        ]
                    case _:
                        pass
            found = await client.call_tool("ask", {"workspace": workspace, "subject": "churn", "view": "meaning"})
            return outcomes, content(found)

    outcomes, found = asyncio.run(ran())
    assert outcomes and set(outcomes) == {"stored"}
    rows = listed_of(found.get("rows"))
    assert any("no order in 60 days" in json.dumps(row, ensure_ascii=False) for row in rows)
    assert not any(str(loaded.root) in json.dumps(row) for row in rows)
