import json

import jsonschema
import pytest
from pydantic import JsonValue

from data_atlas import export, model

from . import compare
from .corpus import Loaded, load_cases
from .replay import Move, Read, Remove, Replay, Say, Write, load_replay


def replayed() -> dict[str, tuple[Loaded, Replay]]:
    return {
        name: (loaded, found)
        for name, loaded in load_cases().items()
        if (found := load_replay(loaded)) is not None
    }


@pytest.fixture(scope="module", params=list(replayed()))
def pair(request: pytest.FixtureRequest) -> tuple[Loaded, Replay]:
    return replayed()[request.param]


def known_paths(loaded: Loaded, replay: Replay) -> set[str]:
    moved = {step.to for step in replay.steps if isinstance(step, Move)}
    return {source.path for source in loaded.case.sources} | moved


def test_steps_name_known_files(pair: tuple[Loaded, Replay]) -> None:
    loaded, replay = pair
    paths = known_paths(loaded, replay)
    kinds = {source.path: source.kind for source in loaded.case.sources}
    problems: list[str] = []
    for step in replay.steps:
        match step:
            case Read(read=path, kind=None) if path not in kinds:
                problems.append(f"read {path} needs a kind")
            case Read(read=path) if path not in paths:
                problems.append(f"read {path} unknown")
            case Say(say=path) if path not in kinds:
                problems.append(f"say {path} unknown")
            case Write(write=path) if not (loaded.root / path).is_file():
                problems.append(f"write {path} missing")
            case Move(move=path) | Remove(remove=path) if path not in paths:
                problems.append(f"{path} unknown")
            case _:
                pass
    assert problems == []


def test_inputs_validate(pair: tuple[Loaded, Replay]) -> None:
    loaded, replay = pair
    validator = jsonschema.Draft202012Validator(export.schema())
    for step in replay.steps:
        match step:
            case Write(write=path):
                document = json.loads((loaded.root / path).read_text())
                model.Document.model_validate(document)
                assert (path, [error.message for error in validator.iter_errors(document)]) == (path, [])
            case _:
                pass


def test_input_quotes_are_in_sources(pair: tuple[Loaded, Replay]) -> None:
    loaded, replay = pair
    writes = [step.write for step in replay.steps if isinstance(step, Write) and step.outcome == "stored"]
    problems: list[str] = []
    for path in writes:
        dataset = compare.load(loaded.root / path)
        for graph in compare.named_graphs(dataset):
            for identifier, quote in compare.evidence(compare.materialize(dataset, "r"), graph):
                if not any(quote in loaded.text(found) for found in loaded.resolve(identifier)):
                    problems.append(f"{path}: {quote!r} not in {identifier}")
    assert problems == []


def test_every_input_graph_has_evidence(pair: tuple[Loaded, Replay]) -> None:
    loaded, replay = pair
    writes = [step.write for step in replay.steps if isinstance(step, Write) and step.outcome == "stored"]
    bare = [
        f"{path}: {graph}"
        for path in writes
        for dataset in [compare.materialize(compare.load(loaded.root / path), "r")]
        for graph in compare.named_graphs(dataset)
        if not compare.evidence(dataset, graph) and not compare.made_by_software(dataset, graph)
    ]
    assert bare == []


def test_say_sources_are_served_by_name(pair: tuple[Loaded, Replay]) -> None:
    loaded, replay = pair
    served = {source.path: source.served_as for source in loaded.case.sources}
    unnamed = [step.say for step in replay.steps if isinstance(step, Say) and not served.get(step.say)]
    assert unnamed == []


def source_refs(value: JsonValue) -> set[str]:
    match value:
        case str() if value.startswith("source:"):
            return {value.removeprefix("source:")}
        case list():
            return {ref for item in value for ref in source_refs(item)}
        case dict():
            return {ref for item in value.values() for ref in source_refs(item)}
        case _:
            return set()


def test_writes_cite_only_sources_already_read(pair: tuple[Loaded, Replay]) -> None:
    loaded, replay = pair
    served = {source.path: source.served_as or source.path for source in loaded.case.sources}
    seen: set[str] = set()
    early: list[str] = []
    for step in replay.steps:
        match step:
            case Read(read=path):
                seen.add(path)
            case Say(say=path):
                seen.add(served.get(path) or path)
            case Write(write=path):
                cited = source_refs(json.loads((loaded.root / path).read_text()))
                early += [f"{path}: {ref}" for ref in sorted(cited - seen)]
            case _:
                pass
    assert early == []
