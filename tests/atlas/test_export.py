from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import time_machine
from rdflib import Graph, URIRef
from rdflib.namespace import PROV

from agent_skills_mcp.atlas.export.graph import build_graph
from agent_skills_mcp.atlas.export.terms import Property
from agent_skills_mcp.atlas.mcp import tag_inventory
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.models.inventory import Reason, Tag

from .files import create_location, write_files
from .reads import find_inventoried
from .tools import call_store, open_store, run_tool, survey_location


def export_graph(database: Path) -> Graph:
    return call_store(open_store(database), build_graph)


def list_times(database: Path, base: str, path: Path) -> dict[Property, datetime]:
    entity = call_store(open_store(database), find_inventoried, str(path.resolve()))
    assert entity is not None
    graph = export_graph(database)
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
    database, location = create_location(tmp_path, contents)
    open_store(database, base=base)
    first = datetime.now(UTC)
    for each in order:
        survey_location(database, str(location / each))
        clock.shift(later)

    times = list_times(database, base, location / folder)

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
    database, location = create_location(tmp_path, {})
    open_store(database, base=base)
    first = datetime.now(UTC)
    for content in contents:
        write_files(location, {name: content})
        survey_location(database, str(location))
        clock.shift(later)
    run_tool(database, tag_inventory, str(location), [Tag(entry=name, reason=reason)])

    times = list_times(database, base, location / name)

    assert times == {
        Property.INSTANCE_OF: first,
        Property.PATH: first,
        Property.CONTENT_HASH: first + later,
        Property.INVENTORY_REASON: first + 2 * later,
    }
