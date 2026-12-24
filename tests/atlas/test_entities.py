import unicodedata
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path, PurePosixPath

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import JsonValue
from rdflib import Literal, URIRef
from rdflib.namespace import OWL, RDFS, SKOS

from agent_skills_mcp.atlas.entities.names import normalize, split_words
from agent_skills_mcp.atlas.errors import ItemsRefused, Refusal
from agent_skills_mcp.atlas.export.graph import build_graph
from agent_skills_mcp.atlas.models.changes import Described, build_server_agent
from agent_skills_mcp.atlas.models.entities import Candidate
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.tools.entities import edit_entity, get_entities, merge_entities

from .files import create_location, survey_files
from .reads import (
    find_candidates,
    find_inventoried,
    list_aliases,
    list_rows,
    read_description,
    read_history,
    read_inventory,
    read_label,
    read_target,
    search_candidates,
)
from .tools import call_store, call_tool, find_database, limit_candidates, open_store, run_tool, survey_location
from .writes import create_entities, create_entity, create_named_entities, create_store, insert_entities, write_merge


def draw_white_space() -> st.SearchStrategy[str]:
    return st.text(alphabet=" \t\n\r\u00a0\u2003\u3000", min_size=1, max_size=3)


@settings(max_examples=300)
@given(st.text())
def test_normalized_has_single_spaces_and_no_ends(name: str) -> None:
    """
    Arrange: any text.
    Act: normalize it.
    Assert: the result has no white space at either end and no run of white space other than one space.
    """
    result = normalize(name)
    assert result == " ".join(result.split())


@settings(max_examples=300)
@given(st.lists(st.text(alphabet=st.characters(categories=["L", "N"]), min_size=1), min_size=1), st.data())
def test_normalized_ignores_white_space_between_words(words: list[str], data: st.DataObject) -> None:
    """
    Arrange: words joined by generated runs of white space, with white space at both ends.
    Act: normalize that text and the words joined by one space.
    Assert: the two results are equal.
    """
    gaps = [data.draw(draw_white_space()) for _ in range(len(words) + 1)]
    spaced = gaps[0] + "".join(word + gap for word, gap in zip(words, gaps[1:], strict=True))
    assert normalize(spaced) == normalize(" ".join(words))


@settings(max_examples=300)
@given(st.text())
def test_normalized_ignores_case(name: str) -> None:
    """
    Arrange: any text.
    Act: normalize the text and its casefolded form.
    Assert: the two results are equal.
    """
    assert normalize(name.casefold()) == normalize(name)


@settings(max_examples=300)
@given(st.text())
def test_normalized_ignores_compatibility_forms(name: str) -> None:
    """
    Arrange: any text.
    Act: normalize the text and its NFKC form.
    Assert: the two results are equal.
    """
    assert normalize(unicodedata.normalize("NFKC", name)) == normalize(name)


def list_styles() -> list[Callable[[list[str]], str]]:
    return [
        " ".join,
        "_".join,
        "-".join,
        ".".join,
        lambda parts: "_".join(parts).upper(),
        lambda parts: parts[0] + "".join(part.capitalize() for part in parts[1:]),
        lambda parts: "".join(part.capitalize() for part in parts),
    ]


@settings(max_examples=300)
@given(
    st.lists(st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=2, max_size=6), min_size=1, max_size=4),
    st.sampled_from(list_styles()),
)
def test_words_same_in_every_identifier_style(parts: list[str], style: Callable[[list[str]], str]) -> None:
    """
    Arrange: lowercase words written in one identifier style. The style is spaced, snake, kebab, dotted, upper snake,
    camel or Pascal case.
    Act: split the written name into words.
    Assert: the words are the original words.
    """
    assert split_words(style(parts)) == parts


@pytest.mark.parametrize("said", ["already has this label and description"])
@pytest.mark.parametrize(
    ("first", "second", "rewrite"),
    [
        pytest.param(("ledger", "table of postings"), ("ledger", "book"), "Table of  postings", id="case-space"),
        pytest.param(("Ⅻ", "ﬁle of numbers"), ("XII", "book"), "file of numbers", id="compatibility"),
    ],
)
def test_rewrite_into_existing_terms_refused(
    tmp_path: Path, first: tuple[str, str], second: tuple[str, str], rewrite: str, said: str
) -> None:
    """
    Arrange: two entities whose labels normalize to the same text, with different descriptions.
    Act: rewrite the second description into one that normalizes to the first.
    Assert: the edit is refused with the first entity's id, and no table changed.
    """
    store = create_store(tmp_path)
    kept, other = create_entities(store, [first, second])
    before = call_store(store, list_rows)

    with pytest.raises(Refusal, match=said) as refused:
        run_tool(find_database(store), edit_entity, other, description=rewrite)

    assert refused.value.wrong.startswith(Letter.ENTITY.format_id(kept))
    assert call_store(store, list_rows) == before


@pytest.mark.parametrize(
    ("argument", "sent"),
    [
        pytest.param("label", "\n", id="label"),
        pytest.param("description", " \t", id="description"),
        pytest.param("aliases", ["a", " "], id="alias"),
    ],
)
@pytest.mark.parametrize(("label", "description"), [("ledger", "table of postings")])
def test_blank_terms_refused(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    description: str,
    argument: str,
    sent: JsonValue,
) -> None:
    """
    Arrange: an entity.
    Act: edit its label, its description or its aliases with only white space.
    Assert: the call is refused and names the argument, and no table changed.
    """
    store = create_store(tmp_path)
    entity = create_entity(store, label, description, [])
    before = call_store(store, list_rows)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(find_database(store)))

    failed, _, message = call_tool("edit_entity", {"entity": Letter.ENTITY.format_id(entity), argument: sent})

    assert failed
    assert f"- {argument}" in message
    assert call_store(store, list_rows) == before


@pytest.mark.parametrize(
    ("label", "descriptions"),
    [pytest.param("ledger", ["table of postings", "database table of postings", "posting table"], id="three")],
)
def test_description_rewrites_stay_in_the_history(tmp_path: Path, label: str, descriptions: list[str]) -> None:
    """
    Arrange: an entity with a first description.
    Act: rewrite its description with each later one.
    Assert: the entity has the last description, and its history holds every description in order.
    """
    store = create_store(tmp_path)
    entity = create_entity(store, label, descriptions[0], [])

    for description in descriptions[1:]:
        run_tool(find_database(store), edit_entity, entity, description=description)

    assert call_store(store, read_description, entity) == descriptions[-1]
    assert call_store(store, read_history, entity)[1:] == [
        Described(before=before, after=after) for before, after in pairwise(descriptions)
    ]


@pytest.mark.parametrize(
    ("label", "description", "other_description"),
    [pytest.param("ledger", "database table of postings", "paper book of accounts", id="ledgers")],
)
@pytest.mark.parametrize("limit", [10])
def test_entities_with_the_same_label_are_both_found(
    tmp_path: Path, label: str, description: str, other_description: str, limit: int
) -> None:
    """
    Arrange: two entities with the same label and different descriptions.
    Act: look up candidates for the label.
    Assert: both are found, the older first.
    """
    store = create_store(tmp_path)
    ids = create_entities(store, [(label, description), (label, other_description)])

    found = call_store(store, search_candidates, label, limit_candidates(limit))

    assert [each.id for each in found] == ids


@pytest.mark.parametrize(
    ("entities", "name", "expected"),
    [
        pytest.param(
            [
                ("customer", "a person who buys", list[str]()),
                ("customer account", "table of customer accounts", ["cust_acct"]),
                ("account", "bookkeeping record", list[str]()),
            ],
            "CUST_ACCT",
            [1, 0],
            id="alias-then-trigram",
        ),
        pytest.param(
            [
                ("ledger", "table of postings", list[str]()),
                ("general ledger", "summary of accounts", list[str]()),
                ("ledgers archive", "old books", list[str]()),
            ],
            " Ledger ",
            [0, 1, 2],
            id="label-then-word-then-trigram",
        ),
        pytest.param(
            [
                ("customer_account", "table of customer accounts", list[str]()),
                ("customer", "a person who buys", list[str]()),
            ],
            "customerAccount",
            [0, 1],
            id="camel-then-word",
        ),
        pytest.param(
            [
                ("HTTPServer", "web server class", list[str]()),
                ("server", "a machine", list[str]()),
            ],
            "http-server",
            [0, 1],
            id="acronym-then-word",
        ),
        pytest.param(
            [("customer.account", "table of customer accounts", list[str]())],
            "CustomerAcct",
            [0],
            id="pascal-word",
        ),
        pytest.param(
            [("ledger", "table of postings", list[str]())],
            "invoice",
            [],
            id="nothing",
        ),
        pytest.param(
            [
                ("reinvoices", "a tool", list[str]()),
                ("invoice", "a bill", list[str]()),
                ("invoices", "table of bills", list[str]()),
            ],
            "invoices",
            [2, 1, 0],
            id="same-then-stem-then-trigram",
        ),
        pytest.param([("order", "a request to buy", list[str]())], "ordering", [0], id="ing"),
        pytest.param([("order", "a request to buy", list[str]())], "ordered", [0], id="ed"),
        pytest.param(
            [("ledger", "table of postings", list[str]())],
            '" OR NEAR(',
            [],
            id="query-syntax-is-text",
        ),
    ],
)
@pytest.mark.parametrize("limit", [10])
def test_candidates_in_tier_order(
    tmp_path: Path, entities: list[tuple[str, str, list[str]]], name: str, expected: list[int], limit: int
) -> None:
    """
    Arrange: entities with labels, descriptions and aliases.
    Act: look up candidates for a name.
    Assert: same normalized label or alias comes first, then full-text matches, then trigram matches, each entity
    once, with its id, label and description.
    """
    store = create_store(tmp_path)
    ids = create_named_entities(store, entities)
    assert call_store(store, search_candidates, name, limit_candidates(limit)) == [
        Candidate(id=ids[index], label=entities[index][0], description=entities[index][1]) for index in expected
    ]


@pytest.mark.parametrize(("label", "count", "limit"), [("ledger", 5, 3), ("ledger", 2, 10)])
def test_candidates_limited(tmp_path: Path, label: str, count: int, limit: int) -> None:
    """
    Arrange: several entities with the same label.
    Act: look up candidates for that label with a limit.
    Assert: at most the limit is returned, oldest first.
    """
    store = create_store(tmp_path)
    ids = create_entities(store, [(label, f"{label} {index}") for index in range(count)])
    assert [each.id for each in call_store(store, search_candidates, label, limit_candidates(limit))] == ids[:limit]


def normalize_terms(terms: tuple[str, str, list[str]]) -> tuple[str, str]:
    label, description, _ = terms
    return normalize(label), normalize(description)


def draw_entities() -> st.SearchStrategy[list[tuple[str, str, list[str]]]]:
    word = st.text(alphabet="abcAB ", min_size=1, max_size=4).filter(lambda each: each.strip() != "")
    return st.lists(
        st.tuples(word, word, st.lists(word, max_size=3)), min_size=2, max_size=6, unique_by=normalize_terms
    )


def draw_pair(data: st.DataObject, ids: list[int]) -> tuple[int, int]:
    one, other = data.draw(st.lists(st.sampled_from(ids), min_size=2, max_size=2, unique=True))
    return one, other


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(draw_entities(), st.data())
def test_merge_keeps_lower_id_and_moves_names(
    tmp_path_factory: pytest.TempPathFactory, entities: list[tuple[str, str, list[str]]], data: st.DataObject
) -> None:
    """
    Arrange: generated entities with labels, descriptions and aliases.
    Act: merge two of them, named in either order.
    Assert: the lower id keeps its label and description, and its aliases gain the other's label and aliases. Lookup of
    the higher id returns the kept entity. Candidates never return the higher id.
    """
    store = create_store(tmp_path_factory.mktemp("merge"))
    ids = create_named_entities(store, entities)
    one, other = draw_pair(data, ids)
    kept, gone = sorted((one, other))
    label, description = call_store(store, read_label, kept), call_store(store, read_description, kept)
    names = {
        name
        for entity in (kept, gone)
        for name in (call_store(store, read_label, entity), *call_store(store, list_aliases, entity))
    }

    merged = write_merge(store, [one, other])

    assert merged == kept
    assert (call_store(store, read_label, kept), call_store(store, read_description, kept)) == (label, description)
    assert {label, *call_store(store, list_aliases, kept)} == names
    assert call_store(store, read_target, gone) == kept
    [found] = run_tool(find_database(store), get_entities, [gone]).result
    assert (found.id, found.redirected_from) == (kept, gone)
    assert all(
        gone not in [each.id for each in call_store(store, search_candidates, name, limit_candidates(20))]
        for name in names
    )


def parametrize_chains() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(("label", "description", "count"), [("name", "thing", 3), ("name", "thing", 4)])


def create_merged_chain(folder: Path, label: str, description: str, count: int) -> tuple[Path, list[int]]:
    store = create_store(folder)
    ids = create_entities(store, [(f"{label} {index}", f"{description} {index}") for index in range(count)])
    for index in reversed(range(1, count)):
        write_merge(store, [ids[index - 1], ids[index]])
    return find_database(store), ids


@parametrize_chains()
def test_every_id_of_a_chain_leads_to_the_live_entity(tmp_path: Path, label: str, description: str, count: int) -> None:
    """
    Arrange: entities merged one after another, each into a lower id.
    Act: look up every id.
    Assert: every id returns the lowest entity, with redirected_from for all but it.
    """
    database, ids = create_merged_chain(tmp_path, label, description, count)

    found = run_tool(database, get_entities, ids).result

    assert [(each.id, each.redirected_from) for each in found] == [
        (ids[0], None),
        *[(ids[0], each) for each in ids[1:]],
    ]


@parametrize_chains()
def test_a_merge_of_a_merged_id_with_its_live_entity_is_refused(
    tmp_path: Path, label: str, description: str, count: int
) -> None:
    """
    Arrange: entities merged one after another, each into a lower id.
    Act: merge the highest id with the lowest one.
    Assert: the merge is refused and names the lowest id.
    """
    database, ids = create_merged_chain(tmp_path, label, description, count)

    with pytest.raises(Refusal, match=f"leads to {Letter.ENTITY.format_id(ids[0])}$"):
        run_tool(database, merge_entities, [ids[0], ids[-1]])


@pytest.mark.parametrize("entities", [["Q1"], ["Q1", "P2"], ["Q1", 2]], ids=["one-id", "other-letter", "number"])
def test_merge_of_one_id_or_no_entity_id_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entities: list[str | int]
) -> None:
    """
    Arrange: a store.
    Act: call merge_entities with one id, with an id of another kind or with a number.
    Assert: the call is refused and names entities.
    """
    store = create_store(tmp_path)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(find_database(store)))

    failed, _, message = call_tool("merge_entities", {"entities": [*entities]})

    assert failed
    assert "- entities" in message


@pytest.mark.parametrize(("label", "description", "unknown"), [("ledger", "table of postings", 999)])
def test_lookup_of_unknown_id_refused(tmp_path: Path, label: str, description: str, unknown: int) -> None:
    """
    Arrange: a store with entities.
    Act: look up a known id together with an unknown one.
    Assert: the whole lookup is refused and names the unknown id.
    """
    store = create_store(tmp_path)
    entity = create_entity(store, label, description, [])

    with pytest.raises(Refusal, match=f"^{Letter.ENTITY.format_id(unknown)} is not an entity"):
        run_tool(find_database(store), get_entities, [entity, unknown])


@pytest.mark.parametrize(
    ("entity", "expected"),
    [
        (
            ("ledger", "database table of postings", ["ledger_tbl"]),
            {
                "id": "Q1",
                "label": "ledger",
                "description": "database table of postings",
                "aliases": ["ledger_tbl"],
            },
        )
    ],
)
def test_get_entities_tool_shape(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    entity: tuple[str, str, list[str]],
    expected: dict[str, str | list[str]],
) -> None:
    """
    Arrange: an entity in the database that DATA_ATLAS_DATABASE names.
    Act: call get_entities on the server for its id.
    Assert: the reply is a list of one entity with its id, label, description and aliases.
    """
    store = create_store(tmp_path)
    kept = create_entity(store, *entity)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(find_database(store)))

    failed, reply, _ = call_tool("get_entities", {"entities": [Letter.ENTITY.format_id(kept)]})

    assert not failed
    assert reply == {"result": [expected]}


@pytest.mark.parametrize(
    ("entities", "expected"),
    [
        (
            [("ledger", "database table of postings", ["ledger_tbl"]), ("Ledger", "postings table", list[str]())],
            {
                "id": "Q1",
                "redirected_from": "Q2",
                "label": "ledger",
                "description": "database table of postings",
                "aliases": ["Ledger", "ledger_tbl"],
            },
        )
    ],
)
def test_get_entities_tool_shape_of_a_merged_id(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    entities: list[tuple[str, str, list[str]]],
    expected: dict[str, str | list[str]],
) -> None:
    """
    Arrange: two entities in the database that DATA_ATLAS_DATABASE names. The second is merged into the first.
    Act: call get_entities on the server for the merged id.
    Assert: the reply is a list of the kept entity, with the merged id in redirected_from.
    """
    store = create_store(tmp_path)
    first, second = create_named_entities(store, entities)
    write_merge(store, [first, second])
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(find_database(store)))

    failed, reply, _ = call_tool("get_entities", {"entities": [Letter.ENTITY.format_id(second)]})

    assert not failed
    assert reply == {"result": [expected]}


@pytest.mark.parametrize(
    ("kept", "gone"),
    [
        pytest.param(
            ("ledger", "table of postings", ["ledger_tbl"]), ("general ledger", "books", list[str]()), id="merge"
        )
    ],
)
@pytest.mark.parametrize(("base", "described"), [("urn:test:", "http://schema.org/description")])
def test_export_has_terms_and_redirects(
    tmp_path: Path, kept: tuple[str, str, list[str]], gone: tuple[str, str, list[str]], base: str, described: str
) -> None:
    """
    Arrange: two entities with terms. The second is merged into the first.
    Act: export the store to RDF.
    Assert: the kept entity has rdfs:label, schema:description and a skos:altLabel per alias. The merged id has only
    owl:sameAs to the kept entity.
    """
    store = create_store(tmp_path)
    first, second = call_store(store, insert_entities, build_server_agent(), [kept, gone])
    write_merge(store, [first, second])
    graph = call_store(store, build_graph)
    subject, redirect = (URIRef(f"{base}{Letter.ENTITY.format_id(each)}") for each in (first, second))
    assert (subject, RDFS.label, Literal(kept[0])) in graph
    assert (subject, URIRef(described), Literal(kept[1])) in graph
    assert set(graph.objects(subject, SKOS.altLabel)) == {Literal(each) for each in [*kept[2], gone[0]]}
    assert list(graph.predicate_objects(redirect)) == [(OWL.sameAs, subject)]


@pytest.mark.parametrize("name", ["file", "directory", "path"])
def test_words_of_the_export_are_no_candidates(tmp_path: Path, name: str) -> None:
    """
    Arrange: a new store.
    Act: look up candidates for a word that only the export uses.
    Assert: nothing is found.
    """
    assert find_candidates(find_database(create_store(tmp_path)), name) == []


@pytest.mark.parametrize(
    ("files", "name", "expected", "description"),
    [
        pytest.param(
            {"db/orders.sql": "select 1;", "db/customers.sql": "select 2;"},
            "orders.sql",
            ["db/orders.sql"],
            "file in the inventory",
            id="one-file",
        ),
        pytest.param(
            {"src/orders.sql": "select 1;", "old/orders.sql": "select 2;", "src/ledger.py": "pass"},
            "orders.sql",
            ["old/orders.sql", "src/orders.sql"],
            "file in the inventory",
            id="same-name-two-folders",
        ),
        pytest.param(
            {"src/OrderBook.py": "pass", "src/ledger.py": "pass"},
            "order_book",
            ["src/OrderBook.py"],
            "file in the inventory",
            id="identifier-style",
        ),
    ],
)
@pytest.mark.parametrize("limit", [10])
def test_inventoried_file_found_by_its_name(
    tmp_path: Path, files: dict[str, str], name: str, expected: list[str], description: str, limit: int
) -> None:
    """
    Arrange: a surveyed folder of files.
    Act: look up candidates for a file name as text would write it.
    Assert: the first candidates are the files with that name, each labeled with its own path, with the file
    description and the file name as alias.
    """
    database, folder = create_location(tmp_path, files)
    survey_location(database, str(folder))
    store = open_store(database)
    found = call_store(store, search_candidates, name, limit_candidates(limit))[: len(expected)]
    assert [each.label for each in found] == [str(folder.resolve() / path) for path in expected]
    assert {each.description for each in found} == {description}
    assert [call_store(store, list_aliases, each.id) for each in found] == [
        [PurePosixPath(path).name] for path in expected
    ]


@pytest.mark.parametrize(
    ("files", "inner", "entry", "outer_entries", "inner_entries"),
    [
        pytest.param({"a.py": "a", "b/c.md": "c"}, "b", "b/c.md", ["a.py", "b/c.md"], ["c.md"], id="subfolder"),
    ],
)
@pytest.mark.parametrize("first", ["inner", "outer"])
@pytest.mark.parametrize("limit", [10])
def test_nested_surveys_reuse_one_entity_per_path(
    tmp_path: Path,
    files: dict[str, str],
    inner: str,
    entry: str,
    outer_entries: list[str],
    inner_entries: list[str],
    first: str,
    limit: int,
) -> None:
    """
    Arrange: a folder with a subfolder.
    Act: survey the subfolder and the folder, in either order.
    Assert: both surveys are accepted. The shared file is one entity, found by its path. Each location lists its own
    files with paths relative to it.
    """
    database, folder = create_location(tmp_path, files)
    order = [folder / inner, folder] if first == "inner" else [folder, folder / inner]
    for location in order:
        survey_location(database, str(location))
    store = open_store(database)
    label = str(folder.resolve() / entry)
    assert [each.label for each in call_store(store, search_candidates, label, limit_candidates(limit))].count(
        label
    ) == 1
    assert [row.entry for row in read_inventory(database, folder)] == outer_entries
    assert [row.entry for row in read_inventory(database, folder / inner)] == inner_entries


@pytest.mark.parametrize(
    ("files", "first", "second", "label", "description"),
    [
        pytest.param({"db/orders.sql": "select 1;"}, "db/orders.sql", None, "orders", "orders table", id="file-worker"),
        pytest.param({"db/orders.sql": "select 1;"}, "db", None, "db", "database folder", id="directory-worker"),
        pytest.param(
            {"db/orders.sql": "select 1;", "db/items.sql": "select 2;"},
            "db/orders.sql",
            "db/items.sql",
            "unused",
            "unused",
            id="file-file",
        ),
    ],
)
def test_merge_with_inventory_entity_refused(
    tmp_path: Path, files: dict[str, str], first: str, second: str | None, label: str, description: str
) -> None:
    """
    Arrange: a surveyed folder, and an entity a worker created.
    Act: merge an inventoried file or directory with the worker's entity, or with another inventoried entity.
    Assert: the merge is refused and names each inventoried id, and nothing is written.
    """
    database, folder = survey_files(tmp_path, files)
    store = open_store(database)
    paths = [str(folder.resolve() / path) for path in (first, second) if path is not None]
    inventoried = [each for path in paths if (each := call_store(store, find_inventoried, path)) is not None]
    entities = [*inventoried, *([create_entity(store, label, description, [])] if second is None else [])]
    before = call_store(store, list_rows)

    with pytest.raises(ItemsRefused) as refused:
        run_tool(database, merge_entities, entities)

    assert len(inventoried) == len(paths)
    assert len(refused.value.refusals) == len(inventoried)
    for entity, why in zip(inventoried, refused.value.refusals.values(), strict=True):
        assert why.wrong.startswith(f"{Letter.ENTITY.format_id(entity)} is a file or directory in the inventory")
    assert call_store(store, list_rows) == before


@pytest.mark.parametrize(("unknown", "said"), [("Q999", "- entities is")])
def test_get_entities_unknown_id_plain_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unknown: str, said: str
) -> None:
    """
    Arrange: a database that DATA_ATLAS_DATABASE names.
    Act: call get_entities on the server with an id the database does not hold.
    Assert: the call fails with one plain-language line that names the entities argument and the id.
    """
    store = create_store(tmp_path)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(find_database(store)))

    failed, _, message = call_tool("get_entities", {"entities": [unknown]})
    assert failed
    assert said in message
    assert unknown in message
