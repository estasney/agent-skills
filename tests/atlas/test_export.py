from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import hypothesis
import pytest
import time_machine
from hypothesis import HealthCheck, given
from hypothesis import strategies as st
from rdflib import RDF, RDFS, XSD, Graph, Literal, URIRef
from rdflib.namespace import PROV

from agent_skills_mcp.atlas.export.graph import build_graph
from agent_skills_mcp.atlas.export.terms import Property
from agent_skills_mcp.atlas.models.changes import SERVER_AGENT, WORKER_AGENT, Agent
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.models.inventory import Kind, Reason, Tag
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tools.inventory import tag_inventory

from .files import create_location, write_files
from .reads import find_inventoried
from .tools import build_settings, call_store, create_database, run_export, run_tool, set_base, survey_location
from .writes import create_loose_entity, create_store


@dataclass(frozen=True)
class Fact:
    direct: list[object]
    stated: list[object]
    sources: list[object]
    agents: list[tuple[object, object]]


def build_fact(value: URIRef | Literal, source: Path, agent: Agent) -> Fact:
    return Fact(
        direct=[value],
        stated=[value],
        sources=[URIRef(source.as_uri())],
        agents=[(PROV[agent.kind], Literal(agent.name))],
    )


def read_facts(graph: Graph, base: str, node: URIRef) -> dict[Property, Fact]:
    found: dict[Property, Fact] = {}
    for used in Property:
        statements = list(graph.objects(node, URIRef(f"{base}prop/{used.value.id}")))
        references = [each for statement in statements for each in graph.objects(statement, PROV.wasDerivedFrom)]
        agents = [each for reference in references for each in graph.objects(reference, PROV.wasAttributedTo)]
        fact = Fact(
            direct=list(graph.objects(node, URIRef(f"{base}prop/direct/{used.value.id}"))),
            stated=[
                value
                for statement in statements
                for value in graph.objects(statement, URIRef(f"{base}prop/statement/{used.value.id}"))
            ],
            sources=[each for reference in references for each in graph.objects(reference, PROV.hadPrimarySource)],
            agents=[(graph.value(agent, RDF.type), graph.value(agent, RDFS.label)) for agent in agents],
        )
        if fact != Fact(direct=[], stated=[], sources=[], agents=[]):
            found[used] = fact
    return found


@pytest.mark.parametrize("base", ["urn:test:"])
@pytest.mark.parametrize(
    ("folder", "name", "text", "reason"),
    [("d", "a.py", "text", Reason.SOURCE), ("a b/c", "é.md", "more text", Reason.TEST_DATA)],
    ids=["one-folder", "two-folders-and-a-space"],
)
def test_the_export_command_writes_every_fact_of_a_file(
    tmp_path: Path, base: str, folder: str, name: str, text: str, reason: Reason
) -> None:
    """
    Arrange: a surveyed location with one file in a folder, and the file tagged.
    Act: run the export command and parse its output as Turtle.
    Assert: the file has its kind, the folder that it is in, its path, its hash and its reason. Each stands on the file
    and on a statement, with the file as source and the agent that recorded it. The top folder has its location.
    """
    settings, location = create_location(tmp_path.resolve(), {f"{folder}/{name}": text})
    call_store(settings.get_engine(), set_base, base)
    survey_location(settings, str(location))
    run_tool(settings, tag_inventory, str(location), [Tag(entry=f"{folder}/{name}", reason=reason)])

    done = run_export(settings.database, {})

    graph = Graph().parse(data=done.stdout, format="turtle")
    file = location / folder / name
    nodes = {
        path: graph.value(predicate=RDFS.label, object=Literal(str(path))) for path in (location, file.parent, file)
    }
    kinds = {kind: URIRef(f"{base}{kind}") for kind in Kind}
    assert read_facts(graph, base, URIRef(str(nodes[file]))) == {
        Property.INSTANCE_OF: build_fact(kinds[Kind.FILE], file, SERVER_AGENT),
        Property.PART_OF: build_fact(URIRef(str(nodes[file.parent])), file, SERVER_AGENT),
        Property.PATH: build_fact(Literal(str(file), datatype=XSD.string), file, SERVER_AGENT),
        Property.CONTENT_HASH: build_fact(
            Literal(sha256(text.encode()).hexdigest(), datatype=XSD.string), file, SERVER_AGENT
        ),
        Property.INVENTORY_REASON: build_fact(Literal(reason.value, datatype=XSD.string), file, WORKER_AGENT),
    }
    assert read_facts(graph, base, URIRef(str(nodes[location]))) == {
        Property.INSTANCE_OF: build_fact(kinds[Kind.DIRECTORY], location, SERVER_AGENT),
        Property.PATH: build_fact(Literal(str(location), datatype=XSD.string), location, SERVER_AGENT),
        Property.LOCATION: build_fact(Literal(location.as_uri(), datatype=XSD.string), location, SERVER_AGENT),
    }


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_the_export_of_a_new_database_has_the_kinds_and_the_properties(tmp_path: Path, name: str) -> None:
    """
    Arrange: a new database.
    Act: export it.
    Assert: it has the label of each kind and of each property, and of nothing else.
    """
    create_database(tmp_path / name)

    graph = export_graph(build_settings(tmp_path / name))

    assert sorted(map(str, graph.objects(None, RDFS.label))) == sorted(
        [*(kind.value for kind in Kind), *(used.value.label for used in Property)]
    )


@hypothesis.settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.text(min_size=1), st.text(min_size=1))
def test_any_label_and_description_survive_the_export(
    tmp_path_factory: pytest.TempPathFactory, label: str, description: str
) -> None:
    """
    Arrange: an entity with a generated label and description, control characters included.
    Act: export the database to Turtle and parse it again.
    Assert: the parse gives the same triples, with the label and the description unchanged.
    """
    store = create_store(tmp_path_factory.mktemp("export")).get_engine()
    create_loose_entity(store, label, description)
    graph = call_store(store, build_graph)

    parsed = Graph().parse(data=graph.serialize(format="turtle"), format="turtle")

    assert set(parsed) == set(graph)
    assert {Literal(label), Literal(description)} <= set(parsed.objects())


def export_graph(settings: Settings) -> Graph:
    return call_store(settings.get_engine(), build_graph)


def list_times(settings: Settings, base: str, path: Path) -> dict[Property, datetime]:
    entity = call_store(settings.get_engine(), find_inventoried, str(path.resolve()))
    assert entity is not None
    graph = export_graph(settings)
    return {
        used: datetime.fromisoformat(str(at))
        for used in Property
        for at in graph.objects(
            URIRef(f"{base}statement/{Letter.ENTITY.format_id(entity)}/{used.value.id}"), PROV.generatedAtTime
        )
    }


@pytest.mark.parametrize("base", ["urn:test:"])
@pytest.mark.parametrize(("contents", "folder"), [({"r/f.txt": "text"}, "r")])
@pytest.mark.parametrize("order", [("r", "."), (".", "r")], ids=["folder-above-later", "folder-itself-later"])
@pytest.mark.parametrize("later", [timedelta(days=30)], ids=["a-month"])
def test_a_fact_whose_time_is_not_recorded_has_no_time_in_the_export(
    tmp_path: Path,
    clock: time_machine.Traveller,
    base: str,
    contents: dict[str, str],
    folder: str,
    order: tuple[str, str],
    later: timedelta,
) -> None:
    """
    Arrange: a folder in another one. Each is surveyed as a location, one a month after the other.
    Act: export the database.
    Assert: the kind and the path of the inner folder have the time of the first survey. The folder that it is part of
    and its place as a location have no time.
    """
    settings, location = create_location(tmp_path, contents)
    call_store(settings.get_engine(), set_base, base)
    first = datetime.now(UTC)
    for each in order:
        survey_location(settings, str(location / each))
        clock.shift(later)

    times = list_times(settings, base, location / folder)

    assert times == {Property.INSTANCE_OF: first, Property.PATH: first}


@pytest.mark.parametrize("base", ["urn:test:"])
@pytest.mark.parametrize(("name", "contents", "reason"), [("a.txt", ["text", "other text"], Reason.DOC)])
@pytest.mark.parametrize("later", [timedelta(days=1)], ids=["a-day"])
def test_a_fact_has_the_time_of_its_last_change_in_the_export(
    tmp_path: Path,
    clock: time_machine.Traveller,
    base: str,
    name: str,
    contents: list[str],
    reason: Reason,
    later: timedelta,
) -> None:
    """
    Arrange: a file that is surveyed, edited and surveyed again a day later, and tagged on the third day.
    Act: export the database.
    Assert: the kind and the path have the time of the first survey, the content that of the second one, and the reason
    that of the tag.
    """
    settings, location = create_location(tmp_path, {})
    call_store(settings.get_engine(), set_base, base)
    first = datetime.now(UTC)
    for content in contents:
        write_files(location, {name: content})
        survey_location(settings, str(location))
        clock.shift(later)
    run_tool(settings, tag_inventory, str(location), [Tag(entry=name, reason=reason)])

    times = list_times(settings, base, location / name)

    assert times == {
        Property.INSTANCE_OF: first,
        Property.PATH: first,
        Property.CONTENT_HASH: first + later,
        Property.INVENTORY_REASON: first + 2 * later,
    }
