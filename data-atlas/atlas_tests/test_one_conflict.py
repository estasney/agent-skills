from pathlib import Path

import pytest
from pydantic import JsonValue

from data_atlas.store import Workspace

from .conflict import (
    CODE,
    CODE_VALUE,
    DOCUMENT,
    DOCUMENT_VALUE,
    LABEL,
    SETTINGS,
    configured,
    disagree,
    listed,
    open_asks,
)
from .people import Room


@pytest.mark.parametrize(("setting", "value"), SETTINGS, ids=[name for name, _ in SETTINGS])
def test_one_conflict_one_question(tmp_path: Path, setting: str, value: JsonValue) -> None:
    room = Room(Workspace(tmp_path))
    disagree(room)
    policy = configured(room, setting, value)
    answer = room.ask(LABEL, policy)
    assert len(answer.questions) == 1
    assert open_asks(room) == 1
    del room
    assert listed(tmp_path) == (1, {"conflict"})


@pytest.mark.parametrize(("setting", "value"), SETTINGS, ids=[name for name, _ in SETTINGS])
def test_reading_again_adds_no_question(tmp_path: Path, setting: str, value: JsonValue) -> None:
    room = Room(Workspace(tmp_path))
    disagree(room)
    policy = configured(room, setting, value)
    room.ask(LABEL, policy)
    room.read("sql/line_profit.sql", CODE, "code", LABEL, CODE_VALUE)
    room.read("docs/glossary.md", DOCUMENT, "document", LABEL, DOCUMENT_VALUE)
    answer = room.ask(LABEL, policy)
    room.ask(LABEL, policy)
    assert len(answer.questions) == 1
    assert open_asks(room) == 1
