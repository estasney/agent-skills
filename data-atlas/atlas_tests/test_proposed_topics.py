import gc
from pathlib import Path

import pytest
from pydantic import JsonValue, TypeAdapter

from data_atlas import mcp, settings
from data_atlas.store import Workspace

from .people import Room, key, meanings, speakers, walk

RULES: list[JsonValue] = [{"topic": "accounts", "people": ["Tove Arden"]}]
SKILL: JsonValue = {"@type": "prov:SoftwareAgent"}
GLOSSARY = "\n".join(f"Under Accounts: term {index} is posted to the ledger." for index in range(60))


def terms(count: int, start: int = 0) -> list[str]:
    return [f"ledger term {index}" for index in range(start, start + count)]


def defined(room: Room, labels: list[str]) -> None:
    for label in labels:
        room.define("Bram Oduya", label, f"a {label} as bram reads it")
        room.define("Tove Arden", label, f"z {label} as tove reads it")


def propose(room: Room, label: str, topic: str = "accounts") -> str:
    room.count += 1
    index = label.rsplit(" ", 1)[-1]
    version = room.file("docs/glossary.md", GLOSSARY, "document")
    return room.cite(
        version,
        f"Under Accounts: term {index} is posted to the ledger.",
        [
            {"@id": f"_:{key(label)}", "rdfs:label": label, "dct:subject": f"_:topic-{key(topic)}"},
            {"@id": f"_:topic-{key(topic)}", "@type": "skos:Concept", "skos:prefLabel": topic},
        ],
        SKILL,
    )


def first(room: Room, subject: str) -> str:
    return speakers(meanings(room.ask(subject))[0])


def order(room: Room, subject: str) -> list[str]:
    return [row.value for row in meanings(room.ask(subject))]


def topic_questions(tmp_path: Path) -> list[dict[str, JsonValue]]:
    gc.collect()
    shown = TypeAdapter(JsonValue).validate_python(
        [group.model_dump(mode="json") for group in mcp.questions(str(tmp_path))]
    )
    return [entry for entry in walk(shown) if entry.get("kind") == "topic" and "questions" in entry]


def reply(room: Room, question: str, state: str) -> None:
    room.say(
        "Tove Arden",
        f"topic tags {state}",
        [
            {
                "@id": "_:reply",
                "@type": "oa:Annotation",
                "oa:motivatedBy": "oa:replying",
                "oa:hasTarget": question,
                "adms:status": f"atlas:statement-state/{state}",
            }
        ],
    )


def withdraw(room: Room, statement: str) -> None:
    room.say(
        "Tove Arden",
        "that one is not an accounts term",
        [
            {
                "@id": statement,
                "prov:wasInvalidatedBy": {
                    "@type": "prov:Activity",
                    "prov:wasAssociatedWith": {"@type": "prov:Person", "rdfs:label": "Tove Arden"},
                    "prov:endedAtTime": "2026-12-02T00:00:00Z",
                    "dct:description": "not an accounts term",
                },
            }
        ],
    )


def built(tmp_path: Path, count: int) -> tuple[Room, dict[str, list[str]], dict[str, str]]:
    room = Room(Workspace(tmp_path))
    labels = [*terms(count), "shelf colour"]
    defined(room, labels)
    before = {label: order(room, label) for label in labels}
    tags = {label: propose(room, label) for label in terms(count)}
    settings.change(room.workspace, "authority", RULES)
    return room, before, tags


def one_question(tmp_path: Path) -> dict[str, JsonValue]:
    found = topic_questions(tmp_path)
    assert len(found) == 1
    return found[0]


def question_id(entry: dict[str, JsonValue]) -> str:
    match entry.get("questions"):
        case [str() as found]:
            return found
        case other:
            raise AssertionError(other)


def test_proposed_tags_rank_the_rule_person_first(tmp_path: Path) -> None:
    room, before, _ = built(tmp_path, 5)
    assert [label for label in terms(5) if "Tove Arden" not in first(room, label)] == []
    assert order(room, "shelf colour") == before["shelf colour"]


def test_one_grouped_question_per_topic(tmp_path: Path) -> None:
    room, _, _ = built(tmp_path, 5)
    for label in terms(5):
        room.ask(label)
    del room
    entry = one_question(tmp_path)
    assert "5" in str(entry.get("ask"))
    values = [found for found in walk(entry.get("values")) if "value" in found and "sources" in found]
    assert sorted(str(found["value"]) for found in values) == sorted(terms(5))
    quotes = [" ".join(str(source.get("quote")) for source in walk(found.get("sources"))) for found in values]
    assert [quote for quote in quotes if "posted to the ledger" not in quote] == []


def test_fifty_terms_one_short_question(tmp_path: Path) -> None:
    room, _, _ = built(tmp_path, 50)
    room.ask(terms(50)[0])
    del room
    entry = one_question(tmp_path)
    ask = str(entry.get("ask"))
    assert "50" in ask
    assert len(ask) <= 300
    values = {str(found["value"]) for found in walk(entry.get("values")) if "value" in found and "sources" in found}
    assert values == set(terms(50))


def test_rejecting_one_restores_its_default_order(tmp_path: Path) -> None:
    room, before, tags = built(tmp_path, 5)
    rejected, *kept = terms(5)
    withdraw(room, tags[rejected])
    assert order(room, rejected) == before[rejected]
    assert [label for label in kept if "Tove Arden" not in first(room, label)] == []


def test_rejected_tag_is_not_proposed_again(tmp_path: Path) -> None:
    room, before, tags = built(tmp_path, 5)
    rejected = terms(5)[0]
    withdraw(room, tags[rejected])
    propose(room, rejected)
    assert order(room, rejected) == before[rejected]
    del room
    entry = one_question(tmp_path)
    values = {str(found["value"]) for found in walk(entry.get("values")) if "value" in found and "sources" in found}
    assert rejected not in values


def test_reject_all_then_new_proposal_opens_one_new_question(tmp_path: Path) -> None:
    room, before, _ = built(tmp_path, 5)
    room.ask(terms(5)[0])
    del room
    old = question_id(one_question(tmp_path))
    room = Room(Workspace(tmp_path))
    room.count = 1000
    reply(room, old, "rejected")
    assert [label for label in terms(5) if order(room, label) != before[label]] == []
    defined(room, terms(1, 5))
    propose(room, terms(1, 5)[0])
    room.ask(terms(1, 5)[0])
    del room
    entry = one_question(tmp_path)
    assert question_id(entry) != old
    values = {str(found["value"]) for found in walk(entry.get("values")) if "value" in found and "sources" in found}
    assert values == set(terms(1, 5))


def test_confirm_all_keeps_the_tags_and_closes_the_question(tmp_path: Path) -> None:
    room, _, _ = built(tmp_path, 5)
    room.ask(terms(5)[0])
    del room
    old = question_id(one_question(tmp_path))
    room = Room(Workspace(tmp_path))
    room.count = 1000
    reply(room, old, "resolved")
    assert [label for label in terms(5) if "Tove Arden" not in first(room, label)] == []
    del room
    assert topic_questions(tmp_path) == []


def test_ignore_setting_stops_proposed_tags_ranking(tmp_path: Path) -> None:
    room, before, _ = built(tmp_path, 5)
    settings.change(room.workspace, "proposed_topics", "ignore")
    assert [label for label in terms(5) if order(room, label) != before[label]] == []
    settings.change(room.workspace, "proposed_topics", "count")
    assert [label for label in terms(5) if "Tove Arden" not in first(room, label)] == []


@pytest.mark.parametrize("setting", ["count", "ignore"])
def test_a_person_tag_is_never_proposed(tmp_path: Path, setting: str) -> None:
    room = Room(Workspace(tmp_path))
    defined(room, ["float margin"])
    room.say(
        "Bram Oduya",
        "float margin belongs to accounts",
        [
            {"@id": "_:float-margin", "rdfs:label": "float margin", "dct:subject": "_:topic-accounts"},
            {"@id": "_:topic-accounts", "@type": "skos:Concept", "skos:prefLabel": "accounts"},
        ],
    )
    settings.change(room.workspace, "authority", RULES)
    settings.change(room.workspace, "proposed_topics", setting)
    assert "Tove Arden" in first(room, "float margin")
    del room
    assert topic_questions(tmp_path) == []


def test_skill_teaches_proposing_topic_tags() -> None:
    skill = Path(__file__).resolve().parents[2] / "catalog" / "skills" / "data-atlas"
    text = "\n".join(path.read_text() for path in skill.rglob("*") if path.is_file()).lower()
    lines = [line for line in text.splitlines() if "topic" in line and "propos" in line]
    assert lines
    assert any("evidence" in line or "quote" in line for line in lines)
