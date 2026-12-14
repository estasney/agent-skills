from pathlib import Path

import pytest
from pydantic import JsonValue

from data_atlas.store import Workspace

from .conflict import (
    CODE_VALUE,
    DOCUMENT_VALUE,
    LABEL,
    SETTINGS,
    VALUES,
    asked_values,
    configured,
    disagree,
    open_asks,
    resolve,
)
from .people import Room, meanings


@pytest.mark.parametrize(("setting", "value"), SETTINGS, ids=[name for name, _ in SETTINGS])
def test_every_row_of_an_open_conflict_is_unsettled(tmp_path: Path, setting: str, value: JsonValue) -> None:
    room = Room(Workspace(tmp_path))
    disagree(room)
    policy = configured(room, setting, value)
    rows = meanings(room.ask(LABEL, policy))
    assert sorted(row.value for row in rows) == sorted([*VALUES.values(), CODE_VALUE, DOCUMENT_VALUE])
    assert [row.value for row in rows if not row.unsettled] == []


@pytest.mark.parametrize(("setting", "value"), SETTINGS, ids=[name for name, _ in SETTINGS])
def test_resolving_settles_every_row(tmp_path: Path, setting: str, value: JsonValue) -> None:
    room = Room(Workspace(tmp_path))
    disagree(room)
    policy = configured(room, setting, value)
    room.ask(LABEL, policy)
    resolve(room)
    answer = room.ask(LABEL, policy)
    rows = meanings(answer)
    assert len(rows) == len(VALUES) + 2
    assert [row.value for row in rows if row.unsettled] == []
    assert open_asks(room) == 0
    assert answer.questions == []


def test_skill_says_what_unsettled_means() -> None:
    skill = Path(__file__).resolve().parents[2] / "catalog" / "skills" / "data-atlas"
    text = "\n".join(path.read_text() for path in skill.rglob("*") if path.is_file())
    lines = [line for line in text.splitlines() if "unsettled" in line.lower()]
    assert any("open question" in line.lower() for line in lines)


@pytest.mark.parametrize(("setting", "value"), SETTINGS, ids=[name for name, _ in SETTINGS])
def test_unsettled_matches_open_questions(tmp_path: Path, setting: str, value: JsonValue) -> None:
    room = Room(Workspace(tmp_path))
    disagree(room)
    policy = configured(room, setting, value)
    rows = meanings(room.ask(LABEL, policy))
    del room
    asked = {found for found, _ in asked_values(tmp_path)}
    assert sorted(row.value for row in rows if row.unsettled) == sorted(asked)
