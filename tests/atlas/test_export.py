import os
import subprocess
import sys
from pathlib import Path

from rdflib import RDFS, Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, SKOS
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas.export import build_rdf_graph
from agent_skills_mcp.atlas.settings import get_engine, get_settings
from tests.atlas.conftest import Atlas


def test_the_graph_has_the_entities_their_names_and_their_mentions(
    data_dir: Path, atlas: Atlas, folder: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: a finished range, with `customer account` merged into `customer_account` and the file linked to `orders`.
    Act: build the graph of the database.
    Assert: the kept entity has its label and its alias, the other id is only the same as it, the file is about its entity, and each quote of a mention is an annotation.
    """
    atlas("merge_entities", entities=[finished["customer_account"], finished["customer account"]])
    path = folder / "docs" / "orders.md"
    atlas("edit_entity", entity=finished["orders"], change={"kind": "link_files", "files": [str(path)]})
    settings = get_settings()

    with Session(get_engine()) as session:
        graph = build_rdf_graph(session, settings)

    space = Namespace("urn:data-atlas:")
    kept, other = space[finished["customer_account"]], space[finished["customer account"]]
    assert (kept, RDFS.label, Literal("customer_account")) in graph
    assert (kept, SKOS.altLabel, Literal("customer account")) in graph
    assert list(graph.predicate_objects(other)) == [(OWL.sameAs, kept)]
    assert (URIRef(path.as_uri()), URIRef("https://schema.org/about"), space[finished["orders"]]) in graph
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
