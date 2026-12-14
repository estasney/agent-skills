import gc
from pathlib import Path

from pydantic import JsonValue, TypeAdapter

from data_atlas import mcp
from data_atlas.store import Workspace

from .people import Room, key, said_by, sources_of, walk


def wonder(room: Room, who: str, words: str, label: str, kind: str, asked: str) -> None:
    node = f"_:{key(label)}"
    room.say(
        who,
        words,
        [
            {"@id": node, "rdfs:label": label},
            {
                "@id": f"_:ask-{key(label)}",
                "@type": "oa:Annotation",
                "oa:motivatedBy": "oa:questioning",
                "dct:subject": node,
                "oa:hasTarget": node,
                "oa:bodyValue": asked,
                "dct:type": f"_:kind-{kind}",
            },
            {"@id": f"_:kind-{kind}", "@type": "skos:Concept", "skos:notation": kind},
        ],
    )


def surfaced(tmp_path: Path) -> JsonValue:
    told(tmp_path)
    gc.collect()
    return TypeAdapter(JsonValue).validate_python(
        [group.model_dump(mode="json") for group in mcp.questions(str(tmp_path))]
    )


def told(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path))
    wonder(
        room,
        "Ines Calder",
        "nobody here can read the ledger copy",
        "ledger copy",
        "access",
        "Who can grant read access to the ledger copy?",
    )
    wonder(
        room,
        "Oskar Lunde",
        "the yard feed comes from somewhere upstream",
        "yard feed",
        "origin",
        "Which system produces the yard feed?",
    )
    room.define("Ines Calder", "dwell time", "minutes a truck waits at the dock")
    room.define("Oskar Lunde", "dwell time", "hours a pallet stays in the yard")
    room.ask("dwell time")


def listed(tmp_path: Path) -> list[dict[str, JsonValue]]:
    return [entry for entry in walk(surfaced(tmp_path)) if "kind" in entry]


def readable(text: JsonValue) -> bool:
    match text:
        case str() if text.strip():
            return "urn:" not in text and "://" not in text and "_:" not in text
        case _:
            return False


def test_each_question_says_its_kind(tmp_path: Path) -> None:
    entries = listed(tmp_path)
    assert sorted({str(entry["kind"]) for entry in entries}) == ["access", "conflict", "origin"]


def test_each_question_has_a_readable_ask(tmp_path: Path) -> None:
    entries = listed(tmp_path)
    assert [entry for entry in entries if not readable(entry.get("ask"))] == []
    asks = {str(entry["kind"]): str(entry["ask"]) for entry in entries}
    assert asks["access"] == "Who can grant read access to the ledger copy?"
    assert asks["origin"] == "Which system produces the yard feed?"


def test_each_question_names_its_subject(tmp_path: Path) -> None:
    wanted = {"access": "ledger copy", "origin": "yard feed", "conflict": "dwell time"}
    groups = [group for group in walk(surfaced(tmp_path)) if "labels" in group]
    named = {
        str(entry["kind"])
        for group in groups
        for entry in walk(group)
        if "kind" in entry and wanted.get(str(entry["kind"]), "\0") in str(group.get("labels"))
    }
    assert named == set(wanted)


def test_conflict_lists_values_with_sources(tmp_path: Path) -> None:
    conflict = next(entry for entry in listed(tmp_path) if entry["kind"] == "conflict")
    values = [found for found in walk(conflict) if "value" in found]
    said = {str(found["value"]): " ".join(said_by(source) for source in sources_of(found)) for found in values}
    assert "Ines Calder" in said.get("minutes a truck waits at the dock", "")
    assert "Oskar Lunde" in said.get("hours a pallet stays in the yard", "")
