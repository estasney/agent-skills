import sqlite3
from pathlib import Path

import pytest
from fastmcp import Client

from agent_skills_mcp.atlas.settings import get_settings
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import ServerSettings, ToolGroup
from tests.atlas.conftest import Atlas
from tests.conftest import run


def test_the_atlas_group_serves_the_tools_with_their_prefix(data_dir: Path) -> None:
    """
    Arrange: server settings that turn on the atlas group only.
    Act: list the tools.
    Assert: the server has the 13 Data Atlas tools and the two settings tools.
    """

    async def list_names() -> list[str]:
        settings = ServerSettings(data_dir=data_dir, tool_groups=frozenset({ToolGroup.atlas}))
        async with Client(build_server(settings)) as client:
            return sorted(tool.name for tool in await client.list_tools())

    assert run(list_names()) == [
        "atlas_create_entities",
        "atlas_edit_entity",
        "atlas_get_entities",
        "atlas_get_mentions",
        "atlas_ingest_location",
        "atlas_list_pending_ranges",
        "atlas_list_unresolved_mentions",
        "atlas_mark_range",
        "atlas_merge_entities",
        "atlas_read_range",
        "atlas_resolve_mentions",
        "atlas_revise_resolutions",
        "atlas_search_entities",
        "get_settings",
        "update_settings",
    ]


def test_the_database_path_starts_at_the_data_directory(data_dir: Path) -> None:
    """
    Arrange: a data directory whose settings file names a relative database.
    Act: get the Data Atlas settings.
    Assert: the database is in the data directory.
    """
    (data_dir / "settings.yaml").write_text("atlas_database: atlas/mine.sqlite3\n")

    settings = get_settings()

    assert settings.database == data_dir / "atlas" / "mine.sqlite3"


def test_a_database_of_an_unknown_version_stops_the_server(data_dir: Path, atlas: Atlas) -> None:
    """
    Arrange: a database file at a migration that this version does not have.
    Act: call a tool, which starts the server.
    Assert: the server does not start.
    """
    with sqlite3.connect(data_dir / "data-atlas.sqlite3") as database:
        database.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        database.execute("INSERT INTO alembic_version VALUES ('e816790ad858')")

    with pytest.raises(Exception, match="e816790ad858"):
        atlas("list_pending_ranges", root_folder=str(data_dir))
