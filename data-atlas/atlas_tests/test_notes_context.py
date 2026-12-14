from pathlib import Path

import pytest
from pydantic import JsonValue, TypeAdapter

from data_atlas import questions
from data_atlas.store import Workspace

from .people import Room, meanings, said_by, sources_of, walk

LABEL = "line profit"
NOTE = "the code column LineProfit holds this value"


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


@pytest.mark.parametrize("node", ["_:line-profit", "_:line-profit-column"])
def test_profit_like_case_has_no_empty_meaning(room: Room, node: str) -> None:
    room.define("Tove Arden", LABEL, "sale price minus unit cost per line")
    room.define("Bram Oduya", LABEL, "revenue minus tax per line")
    room.read("sql/line_profit.sql", "SELECT il.Revenue - il.Cost AS LineProfit", "code", LABEL, "revenue minus cost")
    room.say("Note Writer 0", f"{LABEL}: {NOTE}", [{"@id": node, "rdfs:label": LABEL, "skos:note": NOTE}])
    rows = meanings(room.ask(LABEL))
    assert [row for row in rows if not row.value.strip()] == []
    assert len(rows) == 3
    assert NOTE not in {row.value for row in rows}
    assert shown(room, LABEL, NOTE, "Note Writer 0")


@pytest.mark.parametrize("props", [["skos:note"], ["skos:note", "skos:scopeNote", "skos:editorialNote"]])
def test_notes_only_term_has_no_meaning_row(room: Room, props: list[str]) -> None:
    said = [(f"Note Writer {index}", f"remark {index} on yard slot", prop) for index, prop in enumerate(props)]
    for who, value, prop in said:
        room.define(who, "yard slot", value, prop)
    answer = room.ask("yard slot")
    assert [row for row in meanings(answer) if not row.value.strip()] == []
    assert answer.questions == []
    assert open_asks(room) == 0
    assert [value for who, value, _ in said if not shown(room, "yard slot", value, who)] == []
