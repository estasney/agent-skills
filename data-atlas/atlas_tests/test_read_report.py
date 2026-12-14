import asyncio
import gc
from pathlib import Path

from fastmcp import Client
from pydantic import JsonValue, TypeAdapter

from data_atlas import mcp, model
from data_atlas.mcp import server
from data_atlas.sources import add_source
from data_atlas.store import Workspace
from data_atlas.write import write

from .people import Room, walk

READ = ["sql/orders.sql", "sql/sales.sql", "transcripts/review.md"]
SKIPPED = ["sql/migrate_orders.sql", "sql/migrate_sales.sql"]


def offered(tmp_path: Path, names: list[str], reason: str | None) -> Path:
    root = tmp_path / "workspace"
    mcp.offer_sources(str(root), names, reason)
    gc.collect()
    room = Room(Workspace(root))
    for name in READ:
        room.read(name, f"text of {name}", "code", f"thing in {name}", f"meaning in {name}")
    return root


def rows(root: Path, view: str) -> list[dict[str, JsonValue]]:
    gc.collect()
    shown = TypeAdapter(JsonValue).validate_python(mcp.report(str(root), view).model_dump(mode="json"))
    match shown:
        case {"rows": list() as found}:
            return [row for row in found if isinstance(row, dict)]
        case _:
            return []


def states(root: Path) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for row in rows(root, "read"):
        found.setdefault(str(row.get("state")), []).append(str(row.get("what")))
    return {state: sorted(names) for state, names in found.items()}


def test_offered_not_read_is_skipped(tmp_path: Path) -> None:
    root = offered(tmp_path, SKIPPED, "not offered by the owner yet")
    assert states(root) == {"read": sorted(READ), "skipped": sorted(SKIPPED)}
    reasons = [row.get("why") for row in rows(root, "read") if row.get("state") == "skipped"]
    assert reasons == ["not offered by the owner yet"] * len(SKIPPED)


def test_offering_all_then_reading_some(tmp_path: Path) -> None:
    root = offered(tmp_path, [*READ, *SKIPPED], None)
    assert states(root) == {"read": sorted(READ), "skipped": sorted(SKIPPED)}


def test_glob_is_refused_and_not_stored(tmp_path: Path) -> None:
    root = offered(tmp_path, SKIPPED, None)
    gc.collect()
    path = str(tmp_path / "docs" / "*.md")

    async def called() -> tuple[str, list[str]]:
        async with Client(server()) as client:
            refused = await client.call_tool(
                "read_source",
                {"workspace": str(root), "path": path, "kind": "document", "identifier": "docs/*.md"},
                raise_on_error=False,
            )
            shown = [
                str(
                    (
                        await client.call_tool("report", {"workspace": str(root), "view": view}, raise_on_error=False)
                    ).structured_content
                )
                for view in ("read", "missing", "failures")
            ]
            return str(refused.content), shown

    refused, shown = asyncio.run(called())
    assert "pattern" in refused
    assert [found for found in shown if "*" in found] == []
    assert [found for found in shown if found == "None"] == []


def test_missing_report_has_no_empty_row(tmp_path: Path) -> None:
    root = offered(tmp_path, SKIPPED, None)
    gc.collect()
    room = Room(Workspace(root))
    add_source(room.workspace, tmp_path / "files" / "sql" / "gone.sql", "code", "sql/gone.sql")
    version = room.file("notes/feed.md", "some feed we have no name for", "document")
    selector: JsonValue = {"@type": "oa:TextQuoteSelector", "oa:exact": "some feed we have no name for"}
    statement: JsonValue = {
        "@id": "_:unsure",
        "adms:status": "atlas:statement-state/unresolved",
        "prov:wasDerivedFrom": {"@type": "oa:SpecificResource", "oa:hasSource": version, "oa:hasSelector": selector},
        "@graph": [{"@id": "_:feed", "dct:description": "some feed"}],
    }
    document = model.Document.model_validate({"@context": "context.jsonld", "@graph": [statement]})
    assert [graph.outcome for graph in write(room.workspace, document.graph).graphs] == ["stored"]
    del room
    found = rows(root, "missing")
    assert "sql/gone.sql" in [row.get("what") for row in found]
    assert [row for row in found if not row.get("what") and not list(walk(row.get("sources")))] == []
