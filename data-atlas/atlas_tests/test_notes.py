from pathlib import Path

import pytest
from pydantic import JsonValue, TypeAdapter

from data_atlas import questions
from data_atlas.store import Workspace

from .people import Room, meanings, said_by, sources_of, walk

NOTES = ["skos:note", "skos:scopeNote", "skos:editorialNote"]


@pytest.fixture
def room(tmp_path: Path) -> Room:
    return Room(Workspace(tmp_path))


def open_asks(room: Room) -> int:
    return sum(len(group.questions) for group in questions.groups(room.workspace))


def shown(room: Room, subject: str, value: str, who: str) -> bool:
    answer = TypeAdapter(JsonValue).validate_python(room.ask(subject).model_dump(mode="json"))
    return any(
        found.get("value") == value and any(who in said_by(source) for source in sources_of(found))
        for found in walk(answer)
    )


@pytest.mark.parametrize("count", [1, 3])
def test_notes_do_not_compete_with_a_definition(room: Room, count: int) -> None:
    room.define("Ines Calder", "dwell time", "minutes a truck waits at the dock")
    said = [(f"Note Writer {index}", f"remark number {index} on dwell", NOTES[index % 3]) for index in range(count)]
    for who, value, prop in said:
        room.define(who, "dwell time", value, prop)
    answer = room.ask("dwell time")
    assert answer.questions == []
    assert open_asks(room) == 0
    assert [row.value for row in meanings(answer) if row.value] == ["minutes a truck waits at the dock"]
    assert not any(row.unsettled for row in meanings(answer))
    assert [value for who, value, _ in said if not shown(room, "dwell time", value, who)] == []


def test_two_definitions_still_ask_once(room: Room) -> None:
    room.define("Ines Calder", "dwell time", "minutes a truck waits at the dock")
    room.define("Oskar Lunde", "dwell time", "hours a pallet stays in the yard")
    room.define("Note Writer 0", "dwell time", "measured by the gate system", "skos:note")
    answer = room.ask("dwell time")
    assert open_asks(room) == 1
    assert {row.value for row in meanings(answer) if row.unsettled} == {
        "minutes a truck waits at the dock",
        "hours a pallet stays in the yard",
    }
    assert shown(room, "dwell time", "measured by the gate system", "Note Writer 0")


def test_notes_without_a_definition_still_show(room: Room) -> None:
    room.define("Note Writer 0", "yard slot", "first come first served", "skos:note")
    room.define("Note Writer 1", "yard slot", "only for inbound trucks", "skos:scopeNote")
    answer = room.ask("yard slot")
    assert answer.questions == []
    assert open_asks(room) == 0
    assert not any(row.unsettled for row in meanings(answer))
    assert shown(room, "yard slot", "first come first served", "Note Writer 0")
    assert shown(room, "yard slot", "only for inbound trucks", "Note Writer 1")
