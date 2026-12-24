from pathlib import Path

import pytest

from agent_skills_mcp.atlas.errors import ItemsRefused
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.models.inventory import Row
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tools.extraction import commit, mark, resolve

from .files import create_location, write_pair
from .ranges import build_create, lease_next_range
from .reads import find_inventoried, list_changes
from .tools import build_settings, call_store, run_tool, survey_location

type Pair = dict[str, str]


def find_entity(settings: Settings, path: Path) -> int | None:
    return call_store(settings.get_engine(), find_inventoried, str(path))


@pytest.mark.parametrize("pair", [{"README": "upper", "readme": "lower"}])
def test_both_files_of_a_pair_are_listed_and_a_second_survey_adds_nothing(tmp_path: Path, pair: Pair) -> None:
    """
    Arrange: a folder with two files whose paths differ in letter case.
    Act: survey it twice.
    Assert: both surveys list both files, each file has its own entity, and the second survey records no change.
    """
    settings, location = build_settings(tmp_path / "atlas.sqlite3"), write_pair(tmp_path / "repo", pair)

    first = survey_location(settings, str(location))
    before = list_changes(settings)
    second = survey_location(settings, str(location))

    assert first == second
    assert first.result == [Row(entry=entry) for entry in sorted(pair)]
    assert len({find_entity(settings, location / entry) for entry in pair} - {None}) == len(pair)
    assert list_changes(settings) == before


@pytest.mark.parametrize(("entry", "description"), [("README", "file in the inventory")])
@pytest.mark.parametrize("label", ["README", "readme"])
@pytest.mark.parametrize("directive", ["text=text"])
def test_a_worker_cannot_create_an_entity_with_the_terms_of_a_file(
    tmp_path: Path, entry: str, description: str, label: str, directive: str
) -> None:
    """
    Arrange: a surveyed file with a marked name.
    Act: a worker creates an entity with the description of the file, and its path in the same or another letter case.
    Assert: the create is refused with the id of the file.
    """
    settings, location = create_location(tmp_path, {entry: "text"})
    survey_location(settings, str(location))

    leased = lease_next_range(settings).range
    [item] = run_tool(settings, mark, leased, [directive]).result
    run_tool(settings, commit, leased)
    held = find_entity(settings, location / entry)

    with pytest.raises(ItemsRefused) as refused:
        run_tool(settings, resolve, leased, [build_create(item.id, str(location / label), description)])

    assert held is not None
    assert [each.wrong for each in refused.value.refusals.values()] == [
        f"{Letter.ENTITY.format_id(held)} already has this label and description"
    ]
