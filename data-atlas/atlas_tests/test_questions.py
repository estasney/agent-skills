import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from data_atlas import model, questions, settings
from data_atlas.sources import add_source
from data_atlas.store import Workspace
from data_atlas.write import Written, write

from .corpus import Loaded, load_cases
from .harness import run, swap
from .replay import Read, Write, load_replay


def case(name: str) -> Loaded:
    return load_cases()[name]


def replay_sightings(workspace: Workspace) -> list[Written]:
    loaded = case("question-sightings")
    root = loaded.root
    replay = load_replay(loaded)
    assert replay is not None
    versions: dict[str, str] = {}
    labels: dict[str, str] = {}
    results: list[Written] = []
    kinds = {source.path: source.kind for source in loaded.case.sources}
    for step in replay.steps:
        match step:
            case Read(read=path):
                versions[path] = add_source(workspace, root / path, kinds[path], path).source
            case Write(write=path):
                raw = swap(json.loads((root / path).read_text()), versions)
                written = write(workspace, model.Document.model_validate(raw).graph, labels=labels)
                labels |= written.labels
                results.append(written)
            case _:
                pass
    return results


def asks(workspace: Workspace) -> list[str]:
    return sorted(question for group in questions.groups(workspace) for question in group.questions)


def test_settings_default(tmp_path: Path) -> None:
    found = settings.load(Workspace(tmp_path))
    assert (found.questions, found.surfacing) == ("one per unknown", "grouped")


def test_settings_change_is_kept(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    settings.change(workspace, "questions", "one per sighting")
    assert settings.load(workspace).questions == "one per sighting"
    assert (tmp_path / "settings.toml").is_file()


@pytest.mark.parametrize(("key", "value"), [("questions", "none"), ("surfacing", "never"), ("colour", "blue")])
def test_settings_refuse_unknown(tmp_path: Path, key: str, value: str) -> None:
    workspace = Workspace(tmp_path)
    with pytest.raises(ValidationError):
        settings.change(workspace, key, value)
    assert settings.load(workspace) == settings.Settings()


def test_one_per_unknown_groups_sightings(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    replay_sightings(workspace)
    found = questions.groups(workspace)
    assert [(len(group.questions), group.sightings) for group in found] == [(1, 3)]


def test_one_per_sighting_keeps_each(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    settings.change(workspace, "questions", "one per sighting")
    replay_sightings(workspace)
    found = questions.groups(workspace)
    assert sum(len(group.questions) for group in found) == 3
    assert sum(group.sightings for group in found) == 3


def test_surface_once_then_on_new_sighting(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    results = replay_sightings(workspace)
    assert [[group.sightings for group in result.questions] for result in results] == [[1], [2], [3]]
    assert questions.surface(workspace) == []


def test_on_request_hides_until_asked(tmp_path: Path) -> None:
    workspace = Workspace(tmp_path)
    settings.change(workspace, "surfacing", "on request")
    results = replay_sightings(workspace)
    assert all(result.questions == [] for result in results)
    assert questions.surface(workspace) == []
    assert [group.sightings for group in questions.surface(workspace, asked=True)] == [3]
    assert len(asks(workspace)) == 1


@pytest.mark.parametrize("surfacing", ["grouped", "each", "on request"])
@pytest.mark.parametrize("grouping", ["one per unknown", "one per sighting"])
def test_no_setting_drops_a_question(tmp_path: Path, surfacing: str, grouping: str) -> None:
    workspace = Workspace(tmp_path)
    settings.change(workspace, "surfacing", surfacing)
    settings.change(workspace, "questions", grouping)
    replay_sightings(workspace)
    assert sum(group.sightings for group in questions.groups(workspace)) == 3


def test_withdrawal_echo_is_data(tmp_path: Path) -> None:
    loaded = case("knock-on")
    replay = load_replay(loaded)
    assert replay is not None
    result = run(loaded, replay, tmp_path / "work")
    workspace = Workspace(tmp_path / "work" / "workspace")
    raw = swap(json.loads((loaded.root / "replay/withdraw.jsonld").read_text()), result.seen["replay/withdraw.jsonld"])
    written = write(workspace, model.Document.model_validate(raw).graph, dry_run=True, labels=result.labels)
    endings = [change for outcome in written.graphs for change in outcome.changes if change.kind == "ending"]
    assert [(change.who, change.why) for change in endings] == [(["Ines Costa"], ["it describes the old loader"])]
    assert all(change.when and change.targets for change in endings)


def test_dispute_echo_names_person(tmp_path: Path) -> None:
    loaded = case("change-refused")
    replay = load_replay(loaded)
    assert replay is not None
    result = run(loaded, replay, tmp_path / "work")
    workspace = Workspace(tmp_path / "work" / "workspace")
    raw = swap(json.loads((loaded.root / "replay/dispute.jsonld").read_text()), result.seen["replay/dispute.jsonld"])
    written = write(workspace, model.Document.model_validate(raw).graph, dry_run=True, labels=result.labels)
    disputes = [change for outcome in written.graphs for change in outcome.changes if change.kind == "dispute"]
    assert [(change.who, change.why) for change in disputes] == [(["Kai Berg"], ["Finance pays in 10 days"])]
