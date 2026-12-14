from datetime import UTC, datetime
from pathlib import Path

from pydantic import JsonValue

from data_atlas import model
from data_atlas.sources import add_source
from data_atlas.store import Workspace
from data_atlas.write import write

from .people import Room, meanings


def whens(room: Room, subject: str) -> list[datetime | None]:
    return [
        datetime.fromisoformat(source.when) if source.when else None
        for row in meanings(room.ask(subject))
        for source in row.sources
    ]


def test_words_source_time_shows_as_when(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path / "workspace"))
    room.define("Mira Sandoval", "order value", "value of orders placed in the month")
    found = whens(room, "order value")
    assert found
    assert all(when is not None and when.date().isoformat() == "2026-12-01" for when in found)


def test_file_date_shows_as_when(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path / "workspace"))
    path = tmp_path / "files" / "fiscal.md"
    path.parent.mkdir(parents=True)
    path.write_text("fiscal year: starts 1 November")
    version = add_source(room.workspace, path, "document", "fiscal.md", datetime(2016, 5, 3, tzinfo=UTC)).source
    room.cite(
        version,
        "fiscal year: starts 1 November",
        [{"@id": "_:fy", "rdfs:label": "fiscal year", "skos:definition": "starts 1 November"}],
    )
    assert whens(room, "fiscal year") == [datetime(2016, 5, 3, tzinfo=UTC)]


def test_statement_time_wins_over_source_time(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path / "workspace"))
    path = tmp_path / "files" / "review.md"
    path.parent.mkdir(parents=True)
    path.write_text("00:12:05 Tomas: profit is line profit")
    version = add_source(room.workspace, path, "transcript", "review.md", datetime(2016, 5, 3, tzinfo=UTC)).source
    selector: JsonValue = {"@type": "oa:TextQuoteSelector", "oa:exact": "Tomas: profit is line profit"}
    statement: JsonValue = {
        "@id": "_:said",
        "prov:generatedAtTime": "2016-05-03T00:12:05Z",
        "prov:wasDerivedFrom": {"@type": "oa:SpecificResource", "oa:hasSource": version, "oa:hasSelector": selector},
        "@graph": [{"@id": "_:profit", "rdfs:label": "profit", "skos:definition": "line profit"}],
    }
    document = model.Document.model_validate({"@context": "context.jsonld", "@graph": [statement]})
    assert [graph.outcome for graph in write(room.workspace, document.graph).graphs] == ["stored"]
    assert whens(room, "profit") == [datetime(2016, 5, 3, 0, 12, 5, tzinfo=UTC)]


def test_no_time_is_not_invented(tmp_path: Path) -> None:
    room = Room(Workspace(tmp_path / "workspace"))
    room.read("loader.sql", "select 1 as units", "code", "units moved", "count of stock moves")
    assert whens(room, "units moved") == [None]
