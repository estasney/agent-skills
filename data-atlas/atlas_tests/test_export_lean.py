import asyncio
import json
from pathlib import Path

from fastmcp import Client
from pydantic import JsonValue
from rdflib import Dataset, Graph
from rdflib.compare import isomorphic

from data_atlas.mcp import server
from data_atlas.store import Workspace, dump, export_document

from .people import Room, walk


def filled(tmp_path: Path) -> Path:
    room = Room(Workspace(tmp_path / "workspace"))
    room.define("Tomas Reyes", "profit", "line profit before tax")
    room.define("Devon Pike", "profit", "revenue minus tax")
    room.read("profit.sql", "select il.LineProfit as Profit", "code", "profit", "il.LineProfit")
    room.say(
        "Tomas Reyes",
        "profit is a finance term",
        [
            {"@id": "_:profit", "rdfs:label": "profit", "dct:subject": "_:topic-finance"},
            {"@id": "_:topic-finance", "@type": "skos:Concept", "skos:prefLabel": "finance"},
        ],
    )
    return room.workspace.root


def exported(root: Path) -> dict[str, JsonValue]:
    async def called() -> dict[str, JsonValue]:
        async with Client(server()) as client:
            result = await client.call_tool("export", {"workspace": str(root)})
            match result.structured_content:
                case dict() as found:
                    return found
                case _:
                    return {}

    return asyncio.run(called())


def graphs(text: str) -> dict[str, Graph]:
    dataset = Dataset()
    dataset.parse(data=text, format="json-ld")
    return {str(graph.identifier): graph for graph in dataset.graphs() if len(graph)}


def test_export_has_no_empty_keys(tmp_path: Path) -> None:
    found = exported(filled(tmp_path))
    assert found.get("@graph")
    empty = [key for node in walk(found) for key, value in node.items() if value is None or value in ([], {})]
    assert empty == []


def test_export_keeps_the_same_graph(tmp_path: Path) -> None:
    root = filled(tmp_path)
    lean = graphs(json.dumps(exported(root)))
    full = graphs(dump(export_document(Workspace(root))))
    assert sorted(lean) == sorted(full)
    assert [name for name in full if not isomorphic(lean[name], full[name])] == []
