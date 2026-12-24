from pathlib import Path

import pytest
from rdflib import RDFS

from agent_skills_mcp.atlas.errors import ItemsRefused, Refusal
from agent_skills_mcp.atlas.export.graph import build_graph
from agent_skills_mcp.atlas.models.entities import Found
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.models.inventory import Reason, Row, Tag
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tools.entities import get_entities, search_entities
from agent_skills_mcp.atlas.tools.extraction import commit, count_ranges, mark, resolve
from agent_skills_mcp.atlas.tools.inventory import tag_inventory

from .files import create_location, write_pair
from .ranges import build_create, lease_every_range, lease_next_range
from .reads import Filed, find_inventoried, list_changes, list_entities, read_inventory
from .tools import build_settings, call_store, run_tool, survey_location
from .writes import create_entity, create_store

type Pair = dict[str, str]


def parametrize_pairs() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        "pair",
        [
            pytest.param({"README": "upper", "readme": "lower"}, id="letter-case"),
            pytest.param({"Docs/a.md": "upper", "docs/a.md": "lower"}, id="folders"),
            pytest.param({"a  b.md": "two spaces", "a b.md": "one space"}, id="spaces"),
            pytest.param({"cafe\u0301.md": "decomposed", "caf\u00e9.md": "composed"}, id="unicode-forms"),
        ],
    )


def find_entity(settings: Settings, path: Path) -> int | None:
    return call_store(settings.engine, find_inventoried, str(path))


@parametrize_pairs()
def test_both_files_of_a_pair_are_listed_and_a_second_survey_adds_nothing(tmp_path: Path, pair: Pair) -> None:
    """
    Arrange: a folder with two files whose paths differ in letter case, spaces or Unicode form.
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


@parametrize_pairs()
@pytest.mark.parametrize("newest_first", [True, False], ids=["second-name-first", "first-name-first"])
def test_a_file_added_beside_its_pair_gets_its_own_entity(tmp_path: Path, pair: Pair, *, newest_first: bool) -> None:
    """
    Arrange: a surveyed folder with one file of a pair.
    Act: add the other file and survey again.
    Assert: the first file keeps its entity, and each file is leased once under its own path with its own text.
    """
    held, added = sorted(pair, reverse=newest_first)
    settings, location = create_location(tmp_path, {held: pair[held]})
    survey_location(settings, str(location))
    entity = find_entity(settings, location / held)
    write_pair(location, pair)

    survey_location(settings, str(location))

    assert find_entity(settings, location / held) == entity
    assert find_entity(settings, location / added) not in (None, entity)
    assert sorted((each.path, each.text) for each in lease_every_range(settings)) == sorted(
        (str(location / entry), text) for entry, text in pair.items()
    )


@parametrize_pairs()
@pytest.mark.parametrize("reasons", [(Reason.DOC, Reason.DATA)])
def test_a_tag_reaches_only_its_own_file(tmp_path: Path, pair: Pair, reasons: tuple[Reason, Reason]) -> None:
    """
    Arrange: a surveyed pair.
    Act: tag the two files with different reasons.
    Assert: the inventory is complete, and each file has its own reason.
    """
    settings, location = build_settings(tmp_path / "atlas.sqlite3"), write_pair(tmp_path / "repo", pair)
    survey_location(settings, str(location))
    tags = [Tag(entry=entry, reason=reason) for entry, reason in zip(sorted(pair), reasons, strict=True)]

    checked = run_tool(settings, tag_inventory, str(location), tags)

    assert checked.done
    assert read_inventory(settings, location) == [Filed(entry=each.entry, reason=each.reason) for each in tags]


@parametrize_pairs()
def test_each_file_of_a_pair_keeps_its_path_in_replies_and_the_export(tmp_path: Path, pair: Pair) -> None:
    """
    Arrange: a surveyed pair.
    Act: search for each file name, get both entities, and build the export.
    Assert: every reply and the export give each entity its own path, and each search finds both files.
    """
    settings, location = build_settings(tmp_path / "atlas.sqlite3"), write_pair(tmp_path / "repo", pair)
    survey_location(settings, str(location))
    paths = {find_entity(settings, location / entry): str(location / entry) for entry in pair}

    hits = [run_tool(settings, search_entities, Path(entry).name).result for entry in pair]
    found = run_tool(settings, get_entities, [entity for entity in paths if entity is not None]).result
    labels = {str(label) for label in call_store(settings.engine, build_graph).objects(None, RDFS.label)}

    assert [{each.id: each.label for each in found if each.id in paths} for found in hits] == [paths] * len(hits)
    assert {each.id: each.label for each in found if isinstance(each, Found)} == paths
    assert labels >= set(paths.values())


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(
            {"Docs": "text", "docs/a.md": "lower"}, {"Docs/b.md": "upper", "docs/a.md": "lower"}, id="file-to-folder"
        ),
        pytest.param(
            {"Docs/b.md": "upper", "docs/a.md": "lower"}, {"Docs/b.md/c.md": "c", "docs/B.md/c.md": "c"}, id="deeper"
        ),
    ],
)
def test_a_file_that_becomes_a_folder_beside_its_pair_keeps_its_entity(
    tmp_path: Path, before: Pair, after: Pair
) -> None:
    """
    Arrange: a surveyed folder with a pair of paths.
    Act: replace a file with a folder that has its name, and survey again.
    Assert: the path keeps its entity, and the survey lists the files that are on the disk.
    """
    settings, location = build_settings(tmp_path / "atlas.sqlite3"), write_pair(tmp_path / "repo", before)
    survey_location(settings, str(location))
    entities = {entry: find_entity(settings, location / entry) for entry in before}
    for entry in before.keys() - after.keys():
        (location / entry).unlink()
    write_pair(location, after)

    surveyed = survey_location(settings, str(location))

    assert surveyed.result == [Row(entry=entry) for entry in sorted(after)]
    assert {entry: find_entity(settings, location / entry) for entry in before} == entities


@pytest.mark.parametrize(("old", "new", "text"), [("README", "readme", "alpha\n")])
def test_a_rename_in_letter_case_only_is_a_rename(tmp_path: Path, old: str, new: str, text: str) -> None:
    """
    Arrange: a surveyed file.
    Act: rename the file in letter case only, and survey again.
    Assert: the old path counts as missing, and the text is leased once, under the new path.
    """
    settings, location = create_location(tmp_path, {old: text})
    survey_location(settings, str(location))
    (location / old).rename(location / new)

    surveyed = survey_location(settings, str(location))

    counts = run_tool(settings, count_ranges)
    assert surveyed.result == [Row(entry=new)]
    assert (counts.not_leased, counts.files_missing, counts.files_changed) == (1, 1, 0)
    assert [each.path for each in lease_every_range(settings)] == [str(location / new)]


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


@pytest.mark.parametrize(("entry", "description"), [("README", "file in the inventory")])
@pytest.mark.parametrize("label", ["README", "readme"])
def test_an_entity_of_a_worker_with_the_terms_of_a_file_refuses_the_survey(
    tmp_path: Path, entry: str, description: str, label: str
) -> None:
    """
    Arrange: an entity of a worker that has the path of a file, in the same or another letter case, and its description.
    Act: survey the folder of the file.
    Assert: the survey is refused with the id of the entity, and stores no entity.
    """
    settings, location = create_location(tmp_path, {entry: "text"})
    store = create_store(tmp_path).engine
    entity = create_entity(store, str(location / label), description, [])
    before = call_store(store, list_entities)

    with pytest.raises(Refusal, match=f"^{Letter.ENTITY.format_id(entity)} "):
        survey_location(settings, str(location))

    assert call_store(store, list_entities) == before
