import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from fastmcp import Client
from rdflib import RDFS, Graph, Literal, Namespace
from rdflib.namespace import OWL, SKOS
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.export import build_graph
from agent_skills_mcp.atlas.settings import build_settings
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
        "atlas_commit",
        "atlas_count_ranges",
        "atlas_edit_entity",
        "atlas_get_entities",
        "atlas_get_mentions",
        "atlas_lease_range",
        "atlas_list_inventory",
        "atlas_mark",
        "atlas_merge_entities",
        "atlas_resolve",
        "atlas_revise",
        "atlas_search_entities",
        "atlas_tag_inventory",
        "get_settings",
        "update_settings",
    ]


def test_the_database_path_starts_at_the_data_directory(data_dir: Path) -> None:
    """
    Arrange: a data directory whose settings file names a relative database and a lease time.
    Act: build the Data Atlas settings.
    Assert: the database is in the data directory and the lease time is the one of the file.
    """
    (data_dir / "settings.yaml").write_text("atlas_database: atlas/mine.sqlite3\natlas_lease_seconds: 30\n")

    settings = build_settings(ServerSettings(data_dir=data_dir))

    assert (settings.database, settings.lease_seconds) == (data_dir / "atlas" / "mine.sqlite3", 30)


def test_a_database_of_an_unknown_version_stops_the_server(data_dir: Path, atlas: Atlas) -> None:
    """
    Arrange: a database file that carries the mark of a revision that this version does not have.
    Act: call a tool, which starts the server.
    Assert: the server does not start.
    """
    with sqlite3.connect(data_dir / "data-atlas.sqlite3") as database:
        database.execute("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)")
        database.execute("INSERT INTO alembic_version VALUES ('e816790ad858')")

    with pytest.raises(Exception, match="e816790ad858"):
        atlas("count_ranges")


def test_the_graph_has_the_entities_their_names_and_their_mentions(
    data_dir: Path, atlas: Atlas, finished: dict[str, str]
) -> None:
    """
    Arrange: a finished range, with `customer account` merged into `customer_account`.
    Act: build the graph of the database.
    Assert: the kept entity has its label and its alias, the other id is the same as it, and each mention is an annotation.
    """
    atlas("merge_entities", entities=[finished["customer_account"], finished["customer account"]])
    engine = build_settings(ServerSettings(data_dir=data_dir)).get_engine()

    with Session(engine) as session:
        graph = build_graph(session)

    space = Namespace("urn:data-atlas:")
    kept, other = space[finished["customer_account"]], space[finished["customer account"]]
    assert (kept, RDFS.label, Literal("customer_account")) in graph
    assert (kept, SKOS.altLabel, Literal("customer account")) in graph
    assert (other, OWL.sameAs, kept) in graph
    bodies = list(graph.subject_objects(Namespace("http://www.w3.org/ns/oa#").hasBody))
    assert sorted(str(body) for _, body in bodies) == sorted(
        str(space[finished[name]]) for name in ("customer_account", "customer_account", "SalesOrderHeader", "orders")
    )


def test_the_export_command_writes_the_database_of_the_settings_as_turtle(
    data_dir: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: a data directory with a finished range.
    Act: run the export command with that data directory in the environment.
    Assert: the output parses as Turtle and has the label of an entity.
    """
    done = subprocess.run(
        [sys.executable, "-m", "agent_skills_mcp.atlas.export"],
        env={**os.environ, "AGENT_SKILLS_DATA_DIR": str(data_dir)},
        capture_output=True,
        check=True,
    )

    graph = Graph().parse(data=done.stdout, format="turtle")
    assert Literal("SalesOrderHeader") in set(graph.objects(predicate=RDFS.label))
