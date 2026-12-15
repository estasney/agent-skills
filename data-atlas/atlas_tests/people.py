from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

from pydantic import JsonValue, TypeAdapter

from data_atlas import model
from data_atlas.answer import Answer, Meaning
from data_atlas.answer import answer as answered
from data_atlas.sources import add_source, add_words
from data_atlas.store import Workspace
from data_atlas.write import write


class Room:
    def __init__(self, workspace: Workspace) -> None:
        self.workspace = workspace
        self.labels: dict[str, str] = {}
        self.count = 0

    def say(self, who: str, words: str, graph: list[JsonValue]) -> None:
        self.count += 1
        when = datetime(2026, 12, 1, tzinfo=UTC) + timedelta(minutes=self.count)
        self.cite(add_words(self.workspace, words, who, when).source, words, graph)

    def read(self, name: str, text: str, kind: str, label: str, value: str) -> None:
        self.count += 1
        version = self.file(name, text, kind)
        self.cite(version, text, [{"@id": f"_:{key(label)}", "rdfs:label": label, "skos:definition": value}])

    def file(self, name: str, text: str, kind: str) -> str:
        path = self.workspace.root.parent / "files" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return add_source(self.workspace, path, kind, name).source

    def cite(self, version: str, words: str, graph: list[JsonValue], by: JsonValue = None) -> str:
        selector: JsonValue = {"@type": "oa:TextQuoteSelector", "oa:exact": words}
        target: JsonValue = {"@type": "oa:SpecificResource", "oa:hasSource": version, "oa:hasSelector": selector}
        statement: dict[str, JsonValue] = {"@id": f"_:said{self.count}", "prov:wasDerivedFrom": target, "@graph": graph}
        if by is not None:
            statement["prov:wasAttributedTo"] = by
        written = write(
            self.workspace,
            model.Document.model_validate({"@context": "context.jsonld", "@graph": [statement]}).graph,
            labels=self.labels,
        )
        assert [graph.causes for graph in written.graphs if graph.outcome == "refused"] == []
        self.labels |= written.labels
        return self.labels.get(f"_:said{self.count}", "")

    def define(self, who: str, label: str, value: str, prop: str = "skos:definition") -> None:
        self.say(who, f"{label}: {value}", [{"@id": f"_:{key(label)}", "rdfs:label": label, prop: value}])

    def ask(self, subject: str, policy: list[str] | None = None) -> Answer:
        return answered(self.workspace, subject, "meaning", policy=policy)


def key(label: str) -> str:
    return "".join(char if char.isalnum() else "-" for char in label.lower())


def meanings(answer: Answer) -> list[Meaning]:
    return [row for row in answer.rows if isinstance(row, Meaning)]


def said_by(source: dict[str, JsonValue]) -> str:
    return " ".join(str(source.get(name) or "") for name in ("who", "source"))


def speakers(row: Meaning) -> str:
    return " ".join(
        said_by(TypeAdapter(dict[str, JsonValue]).validate_python(source.model_dump(mode="json")))
        for source in row.sources
    )


def sources_of(found: dict[str, JsonValue]) -> list[dict[str, JsonValue]]:
    return [source for source in walk(found.get("sources")) if "quote" in source or "who" in source]


def walk(value: JsonValue) -> Iterator[dict[str, JsonValue]]:
    match value:
        case dict():
            yield value
            for item in value.values():
                yield from walk(item)
        case list():
            for item in value:
                yield from walk(item)
        case _:
            return
