import gc
from pathlib import Path

from pydantic import JsonValue, TypeAdapter

from data_atlas import mcp, questions, settings

from .people import Room, key, walk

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


def listed(tmp_path: Path) -> tuple[int, set[str]]:
    gc.collect()
    shown = TypeAdapter(JsonValue).validate_python(
        [group.model_dump(mode="json") for group in mcp.questions(str(tmp_path))]
    )
    count = sum(len(found) for group in walk(shown) for found in [group.get("questions")] if isinstance(found, list))
    return count, {str(entry["kind"]) for entry in walk(shown) if "kind" in entry}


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


def asked_values(tmp_path: Path) -> list[tuple[str, list[str]]]:
    gc.collect()
    shown = TypeAdapter(JsonValue).validate_python(
        [group.model_dump(mode="json") for group in mcp.questions(str(tmp_path))]
    )
    entry = next(found for found in walk(shown) if found.get("kind") == "conflict")
    return [
        (str(found["value"]), [str(source.get("source")) for source in walk(found.get("sources"))])
        for found in walk(entry.get("values"))
        if "value" in found
    ]
