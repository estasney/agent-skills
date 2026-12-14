import gc
from pathlib import Path

import pytest
from pydantic import JsonValue, TypeAdapter

from data_atlas import mcp, questions, settings
from data_atlas.store import Workspace

from .people import Room, key, meanings, walk

LABEL = "line profit"
VALUES = {
    "Tove Arden": "sale price minus unit cost per line",
    "Bram Oduya": "revenue minus tax per line",
}
CODE = "SELECT il.Revenue - il.Cost AS LineProfit FROM InvoiceLines il"
CODE_VALUE = "invoice line revenue minus cost"
DOCUMENT = "Line profit is the margin on one invoice line after discounts."
DOCUMENT_VALUE = "margin on one invoice line after discounts"
SETTINGS: list[tuple[str, JsonValue]] = [
    ("none", None),
    ("policy", ["person", "primary"]),
    ("authority", [{"topic": "accounts", "people": ["Tove Arden"]}]),
]


def disagree(room: Room) -> None:
    room.say(
        "Bram Oduya",
        f"{LABEL} belongs to accounts",
        [
            {"@id": f"_:{key(LABEL)}", "rdfs:label": LABEL, "dct:subject": "_:topic-accounts"},
            {"@id": "_:topic-accounts", "@type": "skos:Concept", "skos:prefLabel": "accounts"},
        ],
    )
    for who, value in VALUES.items():
        room.define(who, LABEL, value)
    room.read("sql/line_profit.sql", CODE, "code", LABEL, CODE_VALUE)
    room.read("docs/glossary.md", DOCUMENT, "document", LABEL, DOCUMENT_VALUE)


def configured(room: Room, setting: str, value: JsonValue) -> list[str] | None:
    match setting, value:
        case "authority", list():
            settings.change(room.workspace, "authority", value)
            return None
        case "policy", list():
            return [str(item) for item in value]
        case _:
            return None


def open_asks(room: Room) -> int:
    return sum(len(group.questions) for group in questions.groups(room.workspace))


def listed(tmp_path: Path) -> list[dict[str, JsonValue]]:
    gc.collect()
    shown = TypeAdapter(JsonValue).validate_python(
        [group.model_dump(mode="json") for group in mcp.questions(str(tmp_path))]
    )
    return [entry for entry in walk(shown) if "kind" in entry]


def resolve(room: Room) -> None:
    targets = [question for group in questions.groups(room.workspace) for question in group.questions]
    assert len(targets) == 1
    room.say(
        "Tove Arden",
        "line profit is settled: we use sale price minus unit cost",
        [
            {
                "@id": "_:reply",
                "@type": "oa:Annotation",
                "oa:motivatedBy": "oa:replying",
                "oa:hasTarget": targets[0],
                "adms:status": "atlas:statement-state/resolved",
            }
        ],
    )


@pytest.mark.parametrize(("setting", "value"), SETTINGS, ids=[name for name, _ in SETTINGS])
def test_one_conflict_one_question(tmp_path: Path, setting: str, value: JsonValue) -> None:
    room = Room(Workspace(tmp_path))
    disagree(room)
    policy = configured(room, setting, value)
    answer = room.ask(LABEL, policy)
    assert len(answer.questions) == 1
    assert open_asks(room) == 1
    assert [entry["kind"] for entry in listed(tmp_path)] == ["conflict"]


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
    assert any("disagree" in line.lower() and "decide" in line.lower() for line in lines)
