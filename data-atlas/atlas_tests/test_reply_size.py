import asyncio
from itertools import product
from pathlib import Path

import pytest
from fastmcp import Client
from mcp.types import TextContent
from pydantic import TypeAdapter

from data_atlas.inventory import survey
from data_atlas.mcp import server
from data_atlas.ranges import Item, Stage
from data_atlas.store import Create, Store, server_agent
from skillbuild.models import Harness, load_yaml


class Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    fake = Clock(1000.0)
    monkeypatch.setattr("data_atlas.ranges.moment", fake)
    return fake


@pytest.fixture
def byte_limit() -> int:
    harness = load_yaml(Harness, Path(__file__).resolve().parents[2] / "catalog" / "harnesses" / "copilot.yaml")
    [found] = [each.default for each in harness.result_limits if each.unit == "bytes"]
    return found


@pytest.mark.parametrize(
    ("tables", "roles", "columns"),
    [
        pytest.param(
            ["customer", "account", "order", "invoice", "payment", "product", "shipment", "supplier"],
            ["billing", "delivery", "original"],
            [("id", "BIGINT NOT NULL"), ("name", "VARCHAR(255)"), ("status", "VARCHAR(20)"), ("date", "TIMESTAMP")],
            id="one-column-per-line",
        )
    ],
)
@pytest.mark.parametrize("candidates", [10])
def test_every_reply_for_a_dense_file_is_below_the_copilot_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    clock: Clock,
    byte_limit: int,
    tables: list[str],
    roles: list[str],
    columns: list[tuple[str, str]],
    candidates: int,
) -> None:
    """
    Arrange: the default range size, a file with one identifier per line, and an entity for each identifier, so that
    each name has the most candidates a reply gives.
    Act: mark every identifier of every range, end each lease after its mark commit, and lease each range again.
    Assert: each lease_range reply at both stages and each mark reply is below the limit in copilot.yaml, in bytes.
    """
    names = {
        f"{table}_{role}_{column}": (kind, f"column of the {table} table that holds the {role} {column}")
        for (column, kind), role, table in product(columns, roles, tables)
    }
    location = tmp_path / "repo"
    location.mkdir()
    (location / "schema.sql").write_text("".join(f"    {name} {kind},\n" for name, (kind, _) in names.items()))
    database = tmp_path / "atlas.sqlite3"
    monkeypatch.delenv("DATA_ATLAS_RANGE_MAX", raising=False)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    survey(database, location)
    store = Store(database)
    store.write(server_agent(), [Create(label=name, description=about) for name, (_, about) in names.items()])
    store.close()

    async def replies() -> tuple[list[int], list[int], list[str]]:
        sizes: list[int] = []
        found: list[int] = []
        seen: list[str] = []

        async def call(tool: str, arguments: dict[str, object]) -> dict[str, object]:
            result = await client.call_tool(tool, arguments)
            sizes.extend(len(each.text.encode()) for each in result.content if isinstance(each, TextContent))
            return result.structured_content or {}

        async with Client(server()) as client:
            while len(seen) < len(names):
                leased = await call("lease_range", {})
                here = [line.split()[0] for line in str(leased["text"]).splitlines()]
                marked = await call("mark", {"range": leased["range"], "directives": [f"text={name}" for name in here]})
                await call("commit", {"range": leased["range"]})
                clock.now += 10_000
                again = await call("lease_range", {})
                assert again["stage"] == Stage.RESOLVE
                items = TypeAdapter(list[Item]).validate_python(again["items"])
                await call(
                    "resolve",
                    {
                        "range": again["range"],
                        "decisions": [{"match": {"item": item.id, "entity": item.candidates[0].id}} for item in items],
                    },
                )
                await call("commit", {"range": again["range"]})
                found.extend(
                    len(item.candidates)
                    for item in [*TypeAdapter(list[Item]).validate_python(marked["result"]), *items]
                )
                seen.extend(here)
        return sizes, found, seen

    sizes, found, seen = asyncio.run(replies())

    assert seen == list(names)
    assert set(found) == {candidates}
    assert max(sizes) < byte_limit, max(sizes)
