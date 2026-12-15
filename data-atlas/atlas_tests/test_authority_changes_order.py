from pathlib import Path

import pytest
from pydantic import JsonValue

from data_atlas import settings
from data_atlas.store import Workspace

from .people import Room, meanings, speakers

RULES: list[JsonValue] = [{"topic": "finance", "people": ["Tomas Reyes"]}]


@pytest.fixture(name="room")
def room_fixture(tmp_path: Path) -> Room:
    room = Room(Workspace(tmp_path))
    room.say(
        "Mira Sandoval",
        "profit is a finance term",
        [
            {"@id": "_:profit", "rdfs:label": "profit", "dct:subject": "_:topic-finance"},
            {"@id": "_:topic-finance", "@type": "skos:Concept", "skos:prefLabel": "finance"},
        ],
    )
    room.define("Devon Pike", "profit", "a revenue minus tax")
    room.define("Tomas Reyes", "profit", "z line profit before tax")
    room.read("profit.sql", "select il.LineProfit as Profit", "code", "profit", "il.LineProfit")
    return room


def order(room: Room) -> list[str]:
    return [speakers(row) for row in meanings(room.ask("profit"))]


def test_authority_person_is_not_first_by_default(room: Room) -> None:
    assert "Tomas Reyes" not in order(room)[0]


def test_rule_moves_the_authority_person_first(room: Room) -> None:
    before = order(room)
    settings.change(room.workspace, "authority", RULES)
    after = order(room)
    assert "Tomas Reyes" in after[0]
    assert sorted(after) == sorted(before)
