import asyncio
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import JsonValue
from rdflib import Literal, URIRef
from rdflib.namespace import OWL, RDF, SKOS

from data_atlas.linking import Create, lease_names, link
from data_atlas.marking import lease_range, mark_range
from data_atlas.mcp import server
from data_atlas.rdf import OA, exported
from data_atlas.store import Answer, Ask, Redirect, Store, UnknownQuestion, server_agent
from data_atlas.store import Create as Made

Atlas = Callable[[Mapping[str, str | bytes]], tuple[Store, str]]


def created(atlas: Atlas, text: str, word: str, label: str) -> tuple[Store, str]:
    store, source = atlas({"a.md": text})
    got = lease_range(store, source)
    mark_range(store, got.id, [f"text={word}"])
    leased = lease_names(store, source)
    [item] = leased.items
    [result] = link(store, leased.id, [Create(decision="create", name_items=[item.id], label=label)])
    assert result.entity is not None
    return store, result.entity


def projected(store: Store, entity: str) -> tuple[str | None, list[str], list[tuple[str, int, int, str]]]:
    return (
        store.label(entity),
        store.aliases(entity),
        [(each.id, each.start, each.end, each.quote) for each in store.mentions(entity)],
    )


@pytest.mark.parametrize(
    ("text", "word", "label"), [("the cust_id key\n", "cust_id", "customer"), ("x orderNo y\n", "orderNo", "order")]
)
def test_aliases_and_mention_records_are_written_through_the_change_log(
    atlas: Atlas, text: str, word: str, label: str
) -> None:
    """
    Arrange: an entity made by the link step from one mention.
    Act: rebuild the projections from the change log.
    Assert: the label, the alias and the mention record, with an M id and the mention's offsets, are the same after
    the rebuild.
    """
    store, entity = created(atlas, text, word, label)
    before = projected(store, entity)
    store.rebuild()
    assert projected(store, entity) == before, "the rebuild lost a record"
    at = text.index(word)
    [(record, start, end, quote)] = before[2]
    assert record.startswith("M") and (start, end, quote) == (at, at + len(word), word), f"record {before[2]}"


@pytest.mark.parametrize(
    ("text", "word", "label"), [("a tbl_x b\n", "tbl_x", "table x"), ("q colY r\n", "colY", "column y")]
)
def test_the_export_has_web_annotations_and_alternative_labels(atlas: Atlas, text: str, word: str, label: str) -> None:
    """
    Arrange: an entity made by the link step from one mention.
    Act: export the database to RDF.
    Assert: the alias is a skos:altLabel, and the mention is an oa:Annotation whose body is the entity and whose
    target has the quote and the offsets as selectors.
    """
    store, entity = created(atlas, text, word, label)
    graph = exported(store)
    node = URIRef(f"{store.base}{entity}")
    assert (node, SKOS.altLabel, Literal(word)) in graph
    [annotation] = list(graph.subjects(OA.hasBody, node))
    assert (annotation, RDF.type, OA.Annotation) in graph
    target = graph.value(annotation, OA.hasTarget)
    selectors = set(graph.objects(target, OA.hasSelector))
    assert {graph.value(each, OA.exact) for each in selectors} >= {Literal(word)}
    assert {graph.value(each, OA.start) for each in selectors} >= {Literal(text.index(word))}


@pytest.mark.parametrize(("first", "second"), [("table", "tabular"), ("person", "human")])
def test_a_redirect_keeps_no_content_and_exports_as_same_as(tmp_path: Path, first: str, second: str) -> None:
    """
    Arrange: two entities.
    Act: redirect the first to the second, then rebuild.
    Assert: the first has no label, the redirect survives the rebuild, and the export says owl:sameAs.
    """
    store = Store(tmp_path / "data-atlas.sqlite3")
    [one, two] = store.write(server_agent(), [Made(label=first), Made(label=second)])
    store.write(server_agent(), [Redirect(entity=one, target=two)])
    store.rebuild()
    assert store.label(one) is None and store.redirect_of(one) == two
    assert (URIRef(f"{store.base}{one}"), OWL.sameAs, URIRef(f"{store.base}{two}")) in exported(store)
    store.close()


@pytest.mark.parametrize(("options", "chosen"), [(["approve", "Q1"], "Q1"), (["Q5", "new", "none"], "none")])
def test_questions_and_answers_are_change_log_records(tmp_path: Path, options: list[str], chosen: str) -> None:
    """
    Arrange: a question with options.
    Act: answer it, rebuild, and answer it again.
    Assert: the question id starts with K, the answer survives the rebuild, the question is no longer open, and a
    second answer is refused.
    """
    store = Store(tmp_path / "data-atlas.sqlite3")
    [question] = store.write(server_agent(), [Ask(about="Q3", options=options)])
    store.write(server_agent(), [Answer(question=question, option=chosen)])
    store.rebuild()
    assert question.startswith("K") and store.question(question).answer == chosen
    assert store.questions() == []
    with pytest.raises(UnknownQuestion):
        store.write(server_agent(), [Answer(question=question, option=chosen)])
    store.close()


async def called(steps: list[tuple[str, dict[str, JsonValue]]]) -> list[JsonValue]:
    found: list[JsonValue] = []
    async with Client(server()) as client:
        for name, arguments in steps:
            found.append((await client.call_tool(name, arguments)).structured_content)
    return found


@pytest.mark.parametrize(("text", "word"), [("a widget b\n", "widget"), ("gizmo\n", "gizmo")])
def test_the_steps_run_through_the_mcp_tools_with_the_database_setting(
    tmp_path: Path, database: Path, text: str, word: str
) -> None:
    """
    Arrange: a folder with one text, the database setting and the MCP server.
    Act: list the folder, lease and mark a range, lease and create a name item, and classify the entity, through an
    MCP client.
    Assert: each call succeeds, the entity is an instance of the class, and remaining is empty.
    """
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo" / "a.md").write_text(text)
    [listed] = asyncio.run(called([("inventory_list", {"location": str(tmp_path / "repo")})]))
    [got] = asyncio.run(called([("lease_range", {})]))
    match got:
        case {"id": str() as range_lease, "items": {"text": str()}}:
            pass
        case _:
            raise AssertionError(f"lease_range returned {got}")
    [_, names] = asyncio.run(
        called([("mark_range", {"lease": range_lease, "fragments": [f"text={word}"]}), ("lease_names", {})])
    )
    match names:
        case {"id": str() as names_lease, "items": [{"id": str() as item}]}:
            pass
        case _:
            raise AssertionError(f"lease_names returned {names}")
    [results, entities] = asyncio.run(
        called(
            [
                (
                    "link",
                    {"lease": names_lease, "decisions": [{"decision": "create", "name_items": [item], "label": word}]},
                ),
                ("lease_entities", {}),
            ]
        )
    )
    match results:
        case {"result": [{"applied": True, "entity": str() as entity}]}:
            pass
        case _:
            raise AssertionError(f"link returned {results}")
    match entities:
        case {"id": str() as entities_lease}:
            pass
        case _:
            raise AssertionError(f"lease_entities returned {entities}")
    [classified, left] = asyncio.run(
        called(
            [
                ("classify", {"lease": entities_lease, "decisions": [{"entity": entity, "class": "Q1"}]}),
                ("remaining", {}),
            ]
        )
    )
    assert classified == {"result": [{"applied": True, "entity": entity}]}, f"classify returned {classified}"
    assert left == {}, f"remaining {left}"
    match listed:
        case {"source": str(), "entries": [{"entry": "a.md"}]}:
            pass
        case _:
            raise AssertionError(f"inventory_list returned {listed}")
