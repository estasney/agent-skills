import json
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import JsonValue

from data_atlas import model
from data_atlas.sources import add_source, add_words
from data_atlas.store import Workspace, dump, export_document
from data_atlas.write import write

from .corpus import Loaded, load_cases
from .replay import Move, Read, Remove, Replay, Say, Write, load_replay


@dataclass
class Run:
    document: model.Document
    problems: list[str] = field(default_factory=list)
    versions: dict[str, str] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    seen: dict[str, dict[str, str]] = field(default_factory=dict)


def swap(value: JsonValue, versions: dict[str, str]) -> JsonValue:
    match value:
        case str() if value.startswith("source:"):
            return versions.get(value.removeprefix("source:"), value)
        case list():
            return [swap(item, versions) for item in value]
        case dict():
            return {key: swap(item, versions) for key, item in value.items()}
        case _:
            return value


def run(loaded: Loaded, replay: Replay, work: Path) -> Run:
    files = work / "files"
    shutil.copytree(
        loaded.root, files, ignore=shutil.ignore_patterns("expected", "replay", "case.json", "replay.json", "asks.json")
    )
    workspace = Workspace(work / "workspace")
    kinds = {source.path: source.kind for source in loaded.case.sources}
    served = {source.path: source.served_as for source in loaded.case.sources}
    versions: dict[str, str] = {}
    labels: dict[str, str] = {}
    problems: list[str] = []
    seen: dict[str, dict[str, str]] = {}
    for step in replay.steps:
        match step:
            case Read(read=path, kind=kind, state=state):
                added = add_source(workspace, files / path, kind or kinds[path], path)
                versions[path] = added.source
                if state is not None and added.state != state:
                    problems.append(f"read {path}: {added.state}, expected {state}")
            case Say(say=path, who=who, when=when):
                name = served[path] or path
                added = add_words(workspace, (files / path).read_text(), who, when, name, kinds[path])
                versions[name] = added.source
            case Write(write=path, outcome=outcome):
                seen[path] = dict(versions)
                raw = swap(json.loads((loaded.root / path).read_text()), versions)
                graphs = model.Document.model_validate(raw).graph
                written = write(workspace, graphs, labels=labels)
                labels |= written.labels
                wrong = [graph for graph in written.graphs if (graph.outcome == "refused") != (outcome == "refused")]
                problems += [f"write {path} {graph.label}: {graph.outcome} {graph.causes}" for graph in wrong]
            case Move(move=source, to=target):
                (files / target).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(files / source, files / target)
            case Remove(remove=path):
                (files / path).unlink()
    document = export_document(workspace)
    workspace.store.flush()
    return Run(document, problems, versions, labels, seen)


def main() -> None:
    target = Path(sys.argv[1])
    target.mkdir(parents=True, exist_ok=True)
    for name, loaded in load_cases().items():
        match load_replay(loaded):
            case None:
                pass
            case replay:
                work = target / "work" / name
                shutil.rmtree(work, ignore_errors=True)
                result = run(loaded, replay, work)
                (target / f"{name}.jsonld").write_text(dump(result.document))
                print(name, result.problems or "ok")


if __name__ == "__main__":
    main()
