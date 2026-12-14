import gc
from pathlib import Path

import pytest
from pydantic import JsonValue

from data_atlas import mcp, settings
from data_atlas.sources import person_iri
from data_atlas.store import Workspace

from .people import Room, key, meanings, speakers

PEOPLE = ["Yara Quell", "Zeno Pask", "Abel Fenn"]
RULES: list[JsonValue] = [
    {"topic": "treasury", "people": ["Yara Quell"]},
    {"topic": "freight", "people": ["Zeno Pask"]},
]


def tagged(room: Room, who: str, label: str, topic: str) -> None:
    room.say(
        who,
        f"{label} belongs to {topic}",
        [
            {"@id": f"_:{key(label)}", "rdfs:label": label, "dct:subject": f"_:topic-{key(topic)}"},
            {"@id": f"_:topic-{key(topic)}", "@type": "skos:Concept", "skos:prefLabel": topic},
        ],
    )


@pytest.fixture(name="room")
def room_fixture(tmp_path: Path) -> Room:
    return room(tmp_path)


def room(tmp_path: Path) -> Room:
    room = Room(Workspace(tmp_path))
    tagged(room, "Abel Fenn", "float margin", "treasury")
    tagged(room, "Abel Fenn", "pallet weight", "freight")
    for label in ["float margin", "pallet weight", "shelf colour"]:
        room.define("Abel Fenn", label, f"a {label} as the abel team reads it")
        room.define("Zeno Pask", label, f"y {label} as the zeno team reads it")
        room.define("Yara Quell", label, f"z {label} as the yara team reads it")
    return room


def first(room: Room, subject: str) -> str:
    return speakers(meanings(room.ask(subject))[0])


def values(room: Room, subject: str) -> list[str]:
    return [row.value for row in meanings(room.ask(subject))]


def test_rules_are_a_setting_the_owner_can_see(room: Room) -> None:
    settings.change(room.workspace, "authority", RULES)
    shown = settings.load(room.workspace).model_dump(mode="json")
    assert shown["authority"] == RULES


def test_topic_person_comes_first(room: Room) -> None:
    settings.change(room.workspace, "authority", RULES)
    assert "Yara Quell" in first(room, "float margin")
    assert "Zeno Pask" in first(room, "pallet weight")


def test_no_topic_keeps_the_default_order(room: Room) -> None:
    before = values(room, "shelf colour")
    settings.change(room.workspace, "authority", RULES)
    assert values(room, "shelf colour") == before


def test_removing_a_rule_restores_the_default(room: Room) -> None:
    before = values(room, "float margin")
    settings.change(room.workspace, "authority", RULES)
    assert values(room, "float margin") != before
    settings.change(room.workspace, "authority", RULES[1:])
    assert values(room, "float margin") == before
    assert "Zeno Pask" in first(room, "pallet weight")


@pytest.mark.parametrize("subject", ["float margin", "pallet weight", "shelf colour"])
def test_no_value_is_dropped(room: Room, subject: str) -> None:
    before = sorted(values(room, subject))
    settings.change(room.workspace, "authority", RULES)
    assert sorted(values(room, subject)) == before
    assert len(before) == len(PEOPLE)


def test_engine_names_no_person_or_topic() -> None:
    source = Path(__file__).resolve().parents[1] / "src" / "data_atlas"
    text = "\n".join(path.read_text() for path in source.rglob("*") if path.suffix in {".py", ".rq"})
    words = [*PEOPLE, "treasury", "freight"]
    assert [word for word in words if word in text] == []


def test_topic_follows_broader_concepts(room: Room) -> None:
    room.say(
        "Abel Fenn",
        "cash sweep belongs to liquidity, which is part of treasury",
        [
            {"@id": "_:cash-sweep", "rdfs:label": "cash sweep", "dct:subject": "_:topic-pooling"},
            {
                "@id": "_:topic-pooling",
                "@type": "skos:Concept",
                "skos:prefLabel": "pooling",
                "skos:broader": "_:topic-liquidity",
            },
            {
                "@id": "_:topic-liquidity",
                "@type": "skos:Concept",
                "skos:prefLabel": "liquidity",
                "skos:broader": "_:topic-treasury",
            },
        ],
    )
    for who in ["Abel Fenn", "Zeno Pask", "Yara Quell"]:
        room.define(who, "cash sweep", f"{'a' if who == 'Abel Fenn' else 'z'} sweep as {who} reads it")
    settings.change(room.workspace, "authority", RULES)
    assert "Yara Quell" in first(room, "cash sweep")


def test_rule_names_a_person_by_a_short_name(room: Room) -> None:
    room.say(
        "Abel Fenn",
        "Yara Quell goes by Yara",
        [
            {
                "@id": str(person_iri("Yara Quell")),
                "@type": "prov:Person",
                "rdfs:label": "Yara Quell",
                "skos:altLabel": "Yara",
            }
        ],
    )
    settings.change(room.workspace, "authority", [{"topic": "treasury", "people": ["Yara"]}])
    assert "Yara Quell" in first(room, "float margin")


def test_rule_names_a_person_by_iri(room: Room) -> None:
    settings.change(room.workspace, "authority", [{"topic": "treasury", "people": [str(person_iri("Yara Quell"))]}])
    assert "Yara Quell" in first(room, "float margin")


def test_unmatched_rule_entries_are_reported(tmp_path: Path) -> None:
    built(tmp_path)
    gc.collect()
    rules: list[JsonValue] = [*RULES, {"topic": "no such topic", "people": ["Nobody Known", "Yara Quell"]}]
    changed = mcp.settings(str(tmp_path), "authority", rules).model_dump(mode="json")
    read = mcp.settings(str(tmp_path)).model_dump(mode="json")
    for shown in (changed, read):
        assert shown["authority"] == rules
        assert shown["unmatched_people"] == ["Nobody Known"]
        assert shown["unmatched_topics"] == ["no such topic"]


def built(tmp_path: Path) -> None:
    room(tmp_path)
