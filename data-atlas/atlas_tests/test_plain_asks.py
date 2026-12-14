import gc
from datetime import UTC, datetime
from pathlib import Path

from pydantic import JsonValue, TypeAdapter

from data_atlas import mcp, model
from data_atlas.answer import answer
from data_atlas.sources import add_words
from data_atlas.store import Workspace
from data_atlas.write import write

from .conflict import CODE, CODE_VALUE, DOCUMENT, DOCUMENT_VALUE, LABEL, VALUES
from .people import Room, meanings, walk

SKILL: JsonValue = {"@type": "prov:SoftwareAgent"}
MEDIA = "http://www.w3.org/TR/media-frags/"
SAID = "Tomas Reyes: profit is line profit, and that is a finance term"


def listed(root: Path) -> list[dict[str, JsonValue]]:
    gc.collect()
    shown = TypeAdapter(JsonValue).validate_python(
        [group.model_dump(mode="json") for group in mcp.questions(str(root))]
    )
    return [entry for entry in walk(shown) if "questions" in entry]


def asks(entries: list[dict[str, JsonValue]]) -> list[str]:
    return [str(found["ask"]) for entry in entries for found in walk(entry) if "ask" in found]


def table(room: Room) -> None:
    room.say(
        "Ines Okafor",
        "Fact.Sale holds one row per invoice line",
        [
            {
                "@id": "_:fact-sale",
                "@type": ["dcat:Dataset", "schema:Dataset"],
                "rdfs:label": "Fact.Sale",
                "dct:description": "one row per invoice line",
            }
        ],
    )


def topic_word(room: Room) -> None:
    room.say(
        "Mira Sandoval",
        "order value is a sales term",
        [
            {"@id": "_:order-value", "rdfs:label": "order value", "dct:subject": "_:topic-sales"},
            {"@id": "_:topic-sales", "@type": "skos:Concept", "skos:prefLabel": "sales"},
        ],
    )
    room.define("Mira Sandoval", "order value", "value of orders placed")


def proposed(room: Room) -> None:
    version = add_words(room.workspace, SAID, "Tomas Reyes", datetime(2026, 11, 2, tzinfo=UTC)).source
    room.count += 1
    room.cite(version, SAID, [{"@id": "_:profit", "rdfs:label": "profit", "skos:definition": "line profit"}])
    room.count += 1
    room.cite(
        version,
        SAID,
        [
            {"@id": "_:profit", "rdfs:label": "profit", "dct:subject": "_:topic-finance"},
            {"@id": "_:topic-finance", "@type": "skos:Concept", "skos:prefLabel": "finance"},
        ],
        SKILL,
    )


def test_gap_question_names_the_missing_part(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    table(room)
    answer(room.workspace, "Fact.Sale", "profile")
    del room
    found = asks(listed(tmp_path))
    assert "Who grants access to Fact.Sale?" in found
    assert [ask for ask in found if "not settled" in ask] == []


def test_profile_on_a_topic_word_asks_nothing_about_the_topic(tmp_path: Path) -> None:
    topic_word(Room(Workspace(tmp_path)))
    before = sorted(asks(listed(tmp_path)))
    answer(Workspace(tmp_path), "sales", "profile")
    entries = listed(tmp_path)
    assert sorted(asks(entries)) == before
    assert [entry for entry in entries if "sales" in [str(label) for label in labels_of(entry)]] == []


def labels_of(entry: dict[str, JsonValue]) -> list[JsonValue]:
    match entry.get("labels"):
        case list() as found:
            return found
        case _:
            return []


def test_every_question_has_a_label(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    table(room)
    proposed(room)
    for who, value in VALUES.items():
        room.define(who, LABEL, value)
    answer(room.workspace, "Fact.Sale", "profile")
    room.ask(LABEL)
    del room
    entries = listed(tmp_path)
    kinds = {str(found["kind"]) for entry in entries for found in walk(entry) if "kind" in found}
    assert {"conflict", "topic"} <= kinds
    assert [entry for entry in entries if not labels_of(entry)] == []


def test_conflict_lists_the_same_values_as_ask(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    for who, value in VALUES.items():
        room.define(who, LABEL, value)
    room.ask(LABEL)
    room.read("sql/line_profit.sql", CODE, "code", LABEL, CODE_VALUE)
    room.read("docs/glossary.md", DOCUMENT, "document", LABEL, DOCUMENT_VALUE)
    shown = sorted(row.value for row in meanings(room.ask(LABEL)))
    del room
    entry = next(found for entry in listed(tmp_path) for found in walk(entry) if found.get("kind") == "conflict")
    values = sorted(str(found["value"]) for found in walk(entry.get("values")) if "value" in found)
    assert len(shown) == 4
    assert values == shown


def test_proposed_tag_shows_the_speaker(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    proposed(room)
    del room
    entry = next(found for entry in listed(tmp_path) for found in walk(entry) if found.get("kind") == "topic")
    sources = [source for source in walk(entry.get("values")) if "quote" in source]
    assert sources
    assert [source for source in sources if source.get("who") != "Tomas Reyes"] == []


def test_offset_is_a_place_not_a_date(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    text = "00:12:05 Tomas Reyes: profit is line profit"
    version = room.file("transcripts/metrics-review.md", text, "transcript")
    selectors: JsonValue = [
        {"@type": "oa:TextQuoteSelector", "oa:exact": text},
        {"@type": "oa:FragmentSelector", "rdf:value": "t=00:12:05", "dct:conformsTo": MEDIA},
    ]
    statement: JsonValue = {
        "@id": "_:said",
        "prov:wasAttributedTo": {"@type": "prov:Person", "rdfs:label": "Tomas Reyes"},
        "prov:wasDerivedFrom": {"@type": "oa:SpecificResource", "oa:hasSource": version, "oa:hasSelector": selectors},
        "@graph": [{"@id": "_:profit", "rdfs:label": "profit", "skos:definition": "line profit"}],
    }
    document = model.Document.model_validate({"@context": "context.jsonld", "@graph": [statement]})
    assert [graph.outcome for graph in write(room.workspace, document.graph).graphs] == ["stored"]
    sources = [source for row in meanings(room.ask("profit")) for source in row.sources]
    assert [(source.who, source.at, source.when) for source in sources] == [("Tomas Reyes", "00:12:05", None)]
