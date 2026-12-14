import asyncio
import json
import shutil
from pathlib import Path

from fastmcp import Client

from data_atlas.find import find
from data_atlas.mcp import server

from .live import live


def test_find_gives_ids_and_statements_by_table_field(tmp_path: Path) -> None:
    found = find(live(tmp_path), "Fact.Sale.Total Excluding Tax")
    assert [thing.label for thing in found.things] == ["Fact.Sale.Total Excluding Tax"]
    assert found.things[0].id.startswith("urn:atlas:node:")
    statements = found.things[0].statements
    assert statements
    assert all(statement.id.startswith("urn:atlas:statement:") for statement in statements)
    assert any(statement.quotes for statement in statements)


def test_find_by_label_ignores_case(tmp_path: Path) -> None:
    found = find(live(tmp_path), "REVENUE EXCLUDING TAX")
    assert [thing.label for thing in found.things] == ["revenue excluding tax"]


def test_find_unknown_name_finds_nothing(tmp_path: Path) -> None:
    assert find(live(tmp_path), "no such thing").things == []


def test_find_result_is_small(tmp_path: Path) -> None:
    root = tmp_path / ".atlas"
    shutil.copytree(Path(__file__).parent / "fixtures" / "wwi-live-5" / ".atlas", root)

    async def called() -> tuple[str, str]:
        async with Client(server()) as client:
            found = await client.call_tool("find", {"workspace": str(root), "name": "Fact.Sale"})
            exported = await client.call_tool("export", {"workspace": str(root)})
            return json.dumps(found.structured_content), json.dumps(exported.structured_content)

    found, exported = asyncio.run(called())
    assert "urn:atlas:statement:" in found
    assert len(found) * 20 < len(exported)
