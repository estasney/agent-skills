import asyncio
from pathlib import Path

from fastmcp import Client

from data_atlas.mcp import Budget, budget, server


def calls(limit: Budget | None, workspace: Path, count: int) -> list[tuple[bool, str]]:
    async def called() -> list[tuple[bool, str]]:
        async with Client(server(limit)) as client:
            found: list[tuple[bool, str]] = []
            for _ in range(count):
                result = await client.call_tool("settings", {"workspace": str(workspace)}, raise_on_error=False)
                found.append((result.is_error, getattr(result.content[0], "text", "")))
            return found

    return asyncio.run(called())


def test_calls_past_the_limit_are_refused(tmp_path: Path) -> None:
    results = calls(Budget(2), tmp_path / "workspace", 4)
    assert [error for error, _ in results] == [False, False, True, True]
    assert results[2][1] == "Budget spent. Stop and answer with what you have."


def test_count_file_is_shared_by_servers(tmp_path: Path) -> None:
    count = tmp_path / "count"
    first = calls(Budget(3, count), tmp_path / "workspace", 2)
    second = calls(Budget(3, count), tmp_path / "workspace", 2)
    assert [error for error, _ in first + second] == [False, False, False, True]
    assert count.read_text() == "4"


def test_no_budget_means_no_limit(tmp_path: Path) -> None:
    assert not any(error for error, _ in calls(None, tmp_path / "workspace", 8))
    assert budget({"DATA_ATLAS_CALL_LIMIT": "0"}) is None


def test_budget_reads_the_environment(tmp_path: Path) -> None:
    assert budget({}) == Budget(5)
    assert budget({"DATA_ATLAS_CALL_LIMIT": "40"}) == Budget(40)
    assert budget({"DATA_ATLAS_CALL_LIMIT": "40", "DATA_ATLAS_CALL_COUNT": str(tmp_path / "count")}) == Budget(
        40, tmp_path / "count"
    )
