import asyncio
import unicodedata
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

import pytest
from fastmcp import Client
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pydantic import ValidationError
from rdflib import Literal, URIRef
from rdflib.namespace import OWL, RDFS, SKOS

from agent_skills_mcp.atlas.atlas import Atlas
from agent_skills_mcp.atlas.editing import Create, Terms
from agent_skills_mcp.atlas.entities import BuiltIn, Duplicate, Redirected
from agent_skills_mcp.atlas.export import build_schema_org_namespace
from agent_skills_mcp.atlas.ids import UnknownEntity
from agent_skills_mcp.atlas.lookup import Found
from agent_skills_mcp.atlas.merging import Inventoried, MergeRefused, SameEntity
from agent_skills_mcp.atlas.names import normalize, split_words
from agent_skills_mcp.atlas.records import Agent, Claim, EntityValue, StringValue, build_server_agent
from agent_skills_mcp.atlas.search import Candidate
from agent_skills_mcp.atlas.vocabulary import Start
from tests.replies import join_text

from .reads import apply_edits, read_entity, read_history, read_inventory, rebuild, write_edits, write_merge
from .tools import build_environment_server, build_tools, limit_candidates, open_store


def build_person() -> Agent:
    return Agent(kind="Person", name="tester")


def create_store(folder: Path) -> Atlas:
    return open_store(folder / "atlas.sqlite3", base="urn:test:")


def create_entity(store: Atlas, label: str, description: str, aliases: list[str]) -> str:
    [entity] = write_edits(store, build_person(), [Create(label=label, description=description, aliases=aliases)])
    return entity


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


@pytest.mark.parametrize(
    ("label", "description", "again_label", "again_description"),
    [
        pytest.param("ledger", "database table of postings", "Ledger", "database  table of POSTINGS ", id="case-space"),
        pytest.param("ﬁle", "Ⅻ table", "file", "XII table", id="compatibility"),
    ],
)
def test_create_with_same_label_and_description_refused(
    tmp_path: Path, label: str, description: str, again_label: str, again_description: str
) -> None:
    """
    Arrange: an entity with a label and a description.
    Act: create an entity whose label and description normalize to the same text.
    Assert: the create is refused with the existing entity's id, and nothing is written.
    """
    store = create_store(tmp_path)
    first = create_entity(store, label, description, [])
    before = store.log.list_changes()
    with pytest.raises(Duplicate) as refused:
        write_edits(store, build_person(), [Create(label=again_label, description=again_description)])
    assert refused.value.entity == first
    assert store.log.list_changes() == before


@pytest.mark.parametrize(
    ("label", "description", "other_description"),
    [pytest.param("ledger", "database table of postings", "paper book of accounts", id="ledgers")],
)
@pytest.mark.parametrize("limit", [10])
def test_create_with_same_label_and_other_description_accepted(
    tmp_path: Path, label: str, description: str, other_description: str, limit: int
) -> None:
    """
    Arrange: an entity with a label and a description.
    Act: create an entity with the same label and another description.
    Assert: both entities exist, and a lookup by the label finds both, the older first.
    """
    store = create_store(tmp_path)
    first = create_entity(store, label, description, [])
    second = create_entity(store, label, other_description, [])
    assert [each.id for each in store.search.find_candidates(label, limit_candidates(limit))] == [first, second]


@pytest.mark.parametrize(
    "edit",
    [
        pytest.param({"label": "\n"}, id="label-blank"),
        pytest.param({"description": " \t"}, id="description-blank"),
        pytest.param({"add_aliases": ["a", " "]}, id="alias-blank"),
    ],
)
@pytest.mark.parametrize("entity", ["Q3"])
def test_blank_terms_refused(edit: dict[str, str | list[str]], entity: str) -> None:
    """
    Arrange: a label, a description or an alias with only white space.
    Act: build a terms edit from them.
    Assert: validation refuses it.
    """
    with pytest.raises(ValidationError):
        Terms.model_validate({"entity": entity, **edit})


@pytest.mark.parametrize(
    ("label", "descriptions"),
    [pytest.param("ledger", ["table of postings", "database table of postings", "posting table"], id="three")],
)
def test_description_rewrites_kept_as_revisions(tmp_path: Path, label: str, descriptions: list[str]) -> None:
    """
    Arrange: an entity with a first description.
    Act: rewrite its description with each later one.
    Assert: the entity has the last description, and its history holds every description in order.
    """
    store = create_store(tmp_path)
    entity = create_entity(store, label, descriptions[0], [])
    for description in descriptions[1:]:
        write_edits(store, build_person(), [Terms(entity=entity, description=description)])
    assert store.terms.read_description(entity) == descriptions[-1]
    assert [step.description for step in read_history(store, entity)] == descriptions


@pytest.mark.parametrize(
    ("first", "second", "rewrite"),
    [pytest.param(("ledger", "table of postings"), ("ledger", "book"), "Table of  postings", id="rewrite")],
)
def test_rewrite_into_existing_terms_refused(
    tmp_path: Path, first: tuple[str, str], second: tuple[str, str], rewrite: str
) -> None:
    """
    Arrange: two entities with the same label and different descriptions.
    Act: rewrite the second description into one that normalizes to the first.
    Assert: the edit is refused with the first entity's id, and the second description is unchanged.
    """
    store = create_store(tmp_path)
    kept = create_entity(store, *first, [])
    other = create_entity(store, *second, [])
    with pytest.raises(Duplicate) as refused:
        write_edits(store, build_person(), [Terms(entity=other, description=rewrite)])
    assert refused.value.entity == kept
    assert store.terms.read_description(other) == second[1]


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
    ids = [create_entity(store, *each) for each in entities]
    assert store.search.find_candidates(name, limit_candidates(limit)) == [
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
    ids = [create_entity(store, label, f"{label} {index}", []) for index in range(count)]
    assert [each.id for each in store.search.find_candidates(label, limit_candidates(limit))] == ids[:limit]


def draw_terms() -> st.SearchStrategy[tuple[str, str, list[str]]]:
    word = st.text(alphabet="abcAB ", min_size=1, max_size=4).filter(lambda each: each.strip() != "")
    return st.tuples(word, word, st.lists(word, max_size=3))


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(draw_terms(), min_size=2, max_size=6), st.data())
def test_merge_keeps_lower_id_and_moves_terms(
    tmp_path_factory: pytest.TempPathFactory, entities: list[tuple[str, str, list[str]]], data: st.DataObject
) -> None:
    """
    Arrange: generated entities with labels, descriptions, aliases and a statement each. Duplicates are skipped.
    Act: merge two of them, named in either order.
    Assert: the lower id keeps its label and description. It gains the other's label and aliases as aliases. It also
    gains the other's statement. The higher id redirects to it and has no terms. Lookup of the higher id returns the
    kept entity. Candidates never return the higher id. A rebuild from the log gives the same state.
    """
    store = create_store(tmp_path_factory.mktemp("merge"))
    ids: list[str] = []
    for label, description, aliases in entities:
        with store.database.open_transaction():
            reference = store.ids.ensure_reference(build_person(), f"file:///{len(ids)}")
            try:
                ids += apply_edits(
                    store,
                    build_person(),
                    [
                        Create(
                            label=label,
                            description=description,
                            aliases=aliases,
                            claims=[
                                Claim(
                                    property=Start.PATH,
                                    value=StringValue(value=f"path {len(ids)}"),
                                    references=frozenset({reference}),
                                )
                            ],
                        )
                    ],
                )
            except Duplicate:
                continue
    if len(ids) < 2:
        return
    one, other = data.draw(st.lists(st.sampled_from(ids), min_size=2, max_size=2, unique=True))
    kept, gone = sorted((one, other), key=lambda each: int(each[1:]))
    label, description, aliases = (
        store.terms.read_label(kept),
        store.terms.read_description(kept),
        store.terms.list_aliases(kept),
    )
    gone_names = {*store.terms.list_aliases(gone), store.terms.read_label(gone)}
    paths = {
        each.value.model_dump_json()
        for each in [*store.statements.list_statements(kept), *store.statements.list_statements(gone)]
    }
    assert write_merge(store, build_person(), frozenset({one, other})) == kept
    assert (store.terms.read_label(kept), store.terms.read_description(kept)) == (label, description)
    assert set(store.terms.list_aliases(kept)) == ({*aliases, *gone_names} - {label})
    assert {each.value.model_dump_json() for each in store.statements.list_statements(kept)} == paths
    assert store.terms.read_redirect(gone) == kept
    assert (
        store.terms.read_label(gone),
        store.terms.read_description(gone),
        store.terms.list_aliases(gone),
        store.statements.list_statements(gone),
    ) == (
        None,
        None,
        [],
        [],
    )
    [found] = build_tools(store.database.path).get_entities([gone])
    assert (found.id, found.redirected_from) == (kept, gone)
    assert all(
        gone not in [each.id for each in store.search.find_candidates(name, limit_candidates(20))]
        for name in gone_names
        if name is not None
    )
    before = [
        (
            read_entity(store, each),
            read_history(store, each),
            store.terms.list_aliases(each),
            store.terms.read_redirect(each),
        )
        for each in ids
    ]
    rebuild(store)
    assert [
        (
            read_entity(store, each),
            read_history(store, each),
            store.terms.list_aliases(each),
            store.terms.read_redirect(each),
        )
        for each in ids
    ] == (before)


@pytest.mark.parametrize(("label", "description", "count"), [("name", "thing", 3), ("name", "thing", 4)])
def test_redirects_chain_to_live_entity(tmp_path: Path, label: str, description: str, count: int) -> None:
    """
    Arrange: entities merged one after another, each into a lower id.
    Act: look up every id, edit a redirected id, and merge it with the lowest one.
    Assert: every id returns the lowest entity, with redirected_from for all but it. The edit and the merge are
    refused and name the live entity.
    """
    store = create_store(tmp_path)
    ids = [create_entity(store, f"{label} {index}", f"{description} {index}", []) for index in range(count)]
    for index in reversed(range(1, count)):
        write_merge(store, build_person(), frozenset({ids[index - 1], ids[index]}))
    assert [(each.id, each.redirected_from) for each in build_tools(store.database.path).get_entities(ids)] == [
        (ids[0], None),
        *[(ids[0], each) for each in ids[1:]],
    ]
    with pytest.raises(Redirected) as edited:
        write_edits(store, build_person(), [Terms(entity=ids[-1], description=description)])
    with pytest.raises(SameEntity) as merged:
        store.merger.merge_all([ids[0], ids[-1]], datetime.now(UTC))
    assert edited.value.target == merged.value.entity == ids[0]


@pytest.mark.parametrize("entities", [["Q1"], ["Q1", "P2"], ["P1", "P2"]])
def test_merge_of_one_id_or_a_property_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entities: list[str]
) -> None:
    """
    Arrange: a store.
    Act: call merge_entities with one id, or with a property.
    Assert: the call is refused and names entities.
    """
    store = create_store(tmp_path)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(store.database.path))

    async def call_tool() -> tuple[bool, str]:
        async with Client(build_environment_server()) as client:
            result = await client.call_tool("merge_entities", {"entities": entities}, raise_on_error=False)
            return result.is_error, join_text(result.content)

    failed, message = asyncio.run(call_tool())

    assert failed
    assert "- entities" in message


@pytest.mark.parametrize(("label", "description", "unknown"), [("ledger", "table of postings", "Q999")])
def test_lookup_of_unknown_id_refused(tmp_path: Path, label: str, description: str, unknown: str) -> None:
    """
    Arrange: a store with entities.
    Act: look up a known id together with an unknown one.
    Assert: the whole lookup is refused and names the unknown id.
    """
    store = create_store(tmp_path)
    entity = create_entity(store, label, description, [])
    with pytest.raises(UnknownEntity, match=unknown):
        build_tools(store.database.path).get_entities([entity, unknown])


@pytest.mark.parametrize(
    ("entities", "expected"),
    [
        pytest.param(
            [("ledger", "database table of postings", ["ledger_tbl"]), ("Ledger", "postings table", list[str]())],
            [
                [
                    {
                        "id": "Q3",
                        "label": "ledger",
                        "description": "database table of postings",
                        "aliases": ["ledger_tbl"],
                    }
                ],
                [
                    {
                        "id": "Q3",
                        "redirected_from": "Q4",
                        "label": "ledger",
                        "description": "database table of postings",
                        "aliases": ["Ledger", "ledger_tbl"],
                    }
                ],
            ],
            id="kept-and-merged",
        )
    ],
)
def test_get_entities_tool_shape(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    entities: list[tuple[str, str, list[str]]],
    expected: list[list[dict[str, str | list[str]]]],
) -> None:
    """
    Arrange: two entities in the database that DATA_ATLAS_DATABASE names. The second is merged into the first.
    Act: call get_entities on the server for the kept id, then for the merged id.
    Assert: each reply is a list of one entity with its id, label, description and aliases. The reply for the merged
    id also has redirected_from.
    """
    store = create_store(tmp_path)
    first, second = [create_entity(store, *each) for each in entities]
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(store.database.path))

    async def call_tool(entity: str) -> object:
        async with Client(build_environment_server()) as client:
            result = await client.call_tool("get_entities", {"entities": [entity]})
            return (result.structured_content or {})["result"]

    assert asyncio.run(call_tool(first)) == expected[0]
    write_merge(store, build_person(), frozenset({first, second}))
    assert asyncio.run(call_tool(second)) == expected[1]
    assert Found.model_validate(expected[1][0]).redirected_from == second


@pytest.mark.parametrize(
    ("kept", "gone"),
    [
        pytest.param(
            ("ledger", "table of postings", ["ledger_tbl"]), ("general ledger", "books", list[str]()), id="merge"
        )
    ],
)
def test_export_has_terms_and_redirects(
    tmp_path: Path, kept: tuple[str, str, list[str]], gone: tuple[str, str, list[str]]
) -> None:
    """
    Arrange: two entities with terms. The second is merged into the first.
    Act: export the store to RDF.
    Assert: the kept entity has rdfs:label, schema:description and a skos:altLabel per alias. The merged id has only
    owl:sameAs to the kept entity.
    """
    store = create_store(tmp_path)
    first, second = create_entity(store, *kept), create_entity(store, *gone)
    write_merge(store, build_person(), frozenset({first, second}))
    graph = store.exporter.build_graph()
    subject, redirect = (
        URIRef(f"{store.settings.require_setting('base')}{first}"),
        URIRef(f"{store.settings.require_setting('base')}{second}"),
    )
    assert (subject, RDFS.label, Literal(kept[0])) in graph
    assert (subject, build_schema_org_namespace().description, Literal(kept[1])) in graph
    assert set(graph.objects(subject, SKOS.altLabel)) == {Literal(each) for each in [*kept[2], gone[0]]}
    assert list(graph.predicate_objects(redirect)) == [(OWL.sameAs, subject)]


@pytest.mark.parametrize(
    ("label", "description", "dropped"),
    [
        (
            "ledger",
            "table of postings",
            ["term", "term_words", "term_grams", "trigram_name", "trigram", "description", "alias", "redirect"],
        )
    ],
)
@pytest.mark.parametrize("limit", [10])
def test_older_database_gains_terms_on_open(
    tmp_path: Path, label: str, description: str, dropped: list[str], limit: int
) -> None:
    """
    Arrange: a database with an entity, from which the term tables and the projection version are dropped, as in a
    database made before them.
    Act: open it again.
    Assert: the tables are made and filled from the change log, so lookups find the entity.
    """
    store = create_store(tmp_path)
    entity = create_entity(store, label, description, [])
    for table in dropped:
        store.database.connection.execute(f"DROP TABLE {table}")
    store.database.connection.execute("DELETE FROM setting WHERE name = 'projection'")
    store.database.close()
    again = open_store(store.database.path)
    assert [each.id for each in again.search.find_candidates(label, limit_candidates(limit))] == [entity]
    assert again.terms.read_description(entity) == description


@pytest.mark.parametrize(
    ("label", "description", "name", "tokenizer", "version"),
    [("company", "a business", "companies", "unicode61 remove_diacritics 2", "terms-3")],
)
def test_older_full_text_index_rebuilt_on_open(
    tmp_path: Path, label: str, description: str, name: str, tokenizer: str, version: str
) -> None:
    """
    Arrange: a database whose full-text index has the tokenizer and projection version from before stemming.
    Act: open it again.
    Assert: the full-text index stems words, so the plural finds the entity.
    """
    store = create_store(tmp_path)
    entity = create_entity(store, label, description, [])
    store.database.connection.execute("DROP TABLE term_words")
    store.database.connection.execute(
        f"CREATE VIRTUAL TABLE term_words USING fts5 (entity UNINDEXED, key, tokenize = '{tokenizer}')"
    )
    store.database.connection.execute("UPDATE setting SET value = ? WHERE name = 'projection'", (version,))
    store.database.close()

    again = open_store(store.database.path)

    found = again.database.connection.execute(
        "SELECT entity FROM term_words WHERE term_words MATCH ?", (name,)
    ).fetchall()
    assert [each for (each,) in found] == [entity]


@pytest.mark.parametrize(
    ("name", "label", "description"),
    [
        pytest.param("file", "file", "a file on disk", id="class-label"),
        pytest.param("instance of", "instance", "one thing of a kind", id="property-label"),
    ],
)
@pytest.mark.parametrize("limit", [10])
def test_built_in_entities_never_candidates(
    tmp_path: Path, name: str, label: str, description: str, limit: int
) -> None:
    """
    Arrange: a store with its built-in classes and properties, and one entity a worker created.
    Act: look up candidates for the name of a built-in entity.
    Assert: only the worker's entity is returned.
    """
    store = create_store(tmp_path)
    entity = create_entity(store, label, description, [])
    assert [each.id for each in store.search.find_candidates(name, limit_candidates(limit))] == [entity]


@pytest.mark.parametrize(("label", "description"), [("ledger", "table of postings")])
def test_server_entity_inside_duplicate_check(tmp_path: Path, label: str, description: str) -> None:
    """
    Arrange: an entity with a label and a description, created by the server.
    Act: a worker creates an entity with the same label and description.
    Assert: the create is refused with the server's entity id.
    """
    store = create_store(tmp_path)
    [server_made] = write_edits(store, build_server_agent(), [Create(label=label, description=description)])
    with pytest.raises(Duplicate) as refused:
        create_entity(store, label, description, [])
    assert refused.value.entity == server_made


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
    folder = tmp_path / "repo"
    for path, content in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(content)
    database = tmp_path / "atlas.sqlite3"
    build_tools(database).list_inventory(str(folder))
    store = open_store(database)
    found = store.search.find_candidates(name, limit_candidates(limit))[: len(expected)]
    assert [each.label for each in found] == [str(folder.resolve() / path) for path in expected]
    assert {each.description for each in found} == {description}
    assert [store.terms.list_aliases(each.id) for each in found] == [[PurePosixPath(path).name] for path in expected]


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
    folder = tmp_path / "repo"
    for path, content in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(content)
    database = tmp_path / "atlas.sqlite3"
    order = [folder / inner, folder] if first == "inner" else [folder, folder / inner]
    for location in order:
        build_tools(database).list_inventory(str(location))
    store = open_store(database)
    label = str(folder.resolve() / entry)
    assert [each.label for each in store.search.find_candidates(label, limit_candidates(limit))].count(label) == 1
    assert [row.entry for row in read_inventory(database, folder)] == outer_entries
    assert [row.entry for row in read_inventory(database, folder / inner)] == inner_entries


@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        pytest.param(
            ["a.py", "b/c.md"],
            [
                ("a.py", "file in the inventory"),
                ("b", "directory in the inventory"),
                ("b/c.md", "file in the inventory"),
            ],
            id="files-and-folder",
        )
    ],
)
def test_older_inventory_named_on_open(tmp_path: Path, entries: list[str], expected: list[tuple[str, str]]) -> None:
    """
    Arrange: a database with inventory entities written without terms, as before terms existed, and no projection
    version.
    Act: open it again.
    Assert: each file and folder gets its absolute path as label, its name as alias and its fixed description,
    written through the change log.
    """
    root = tmp_path / "repo"
    store = create_store(tmp_path)
    with store.database.open_transaction():
        run = store.ids.ensure_reference(build_server_agent(), root.as_uri())

        def build_claim(prop: Start, value: StringValue | EntityValue) -> Claim:
            return Claim(property=prop, value=value, references=frozenset({run}))

        [source] = apply_edits(
            store,
            build_server_agent(),
            [
                Create(
                    claims=[
                        build_claim(Start.INSTANCE_OF, EntityValue(id=Start.DIRECTORY)),
                        build_claim(Start.LOCATION, StringValue(value=root.as_uri())),
                    ]
                )
            ],
        )
        made = {".": source}
        for entry in sorted({str(PurePosixPath(each).parent) for each in entries} - {"."}):
            [made[entry]] = apply_edits(
                store,
                build_server_agent(),
                [
                    Create(
                        claims=[
                            build_claim(Start.INSTANCE_OF, EntityValue(id=Start.DIRECTORY)),
                            build_claim(Start.PATH, StringValue(value=entry)),
                            build_claim(Start.PART_OF, EntityValue(id=source)),
                        ]
                    )
                ],
            )
        for entry in entries:
            [made[entry]] = apply_edits(
                store,
                build_server_agent(),
                [
                    Create(
                        claims=[
                            build_claim(Start.INSTANCE_OF, EntityValue(id=Start.FILE)),
                            build_claim(Start.PATH, StringValue(value=entry)),
                            build_claim(Start.PART_OF, EntityValue(id=made[str(PurePosixPath(entry).parent)])),
                        ]
                    )
                ],
            )
    store.database.connection.execute("DELETE FROM setting WHERE name = 'projection'")
    store.database.close()
    again = open_store(store.database.path)
    assert [
        (
            again.terms.read_label(made[entry]),
            again.terms.read_description(made[entry]),
            again.terms.list_aliases(made[entry]),
        )
        for entry, _ in expected
    ] == [(str(root / entry), description, [PurePosixPath(entry).name]) for entry, description in expected]
    assert again.terms.read_label(source) == str(root)
    assert all(change.agent == build_server_agent() for change in again.log.list_changes()[-len(made) :])


@pytest.mark.parametrize(
    ("label", "statement"),
    [("ledger", Claim(property="P999", value=StringValue(value="x"), references=frozenset({"urn:x"})))],
)
def test_a_create_that_fails_on_its_claims_leaves_nothing(tmp_path: Path, label: str, statement: Claim) -> None:
    """
    Arrange: a store, and a create whose claim names an unknown property.
    Act: apply the create.
    Assert: it is refused, every table is as it was, also the one that hands out ids.
    """
    store = create_store(tmp_path)
    before = list(store.database.connection.iterdump())

    with pytest.raises(UnknownEntity):
        write_edits(store, build_person(), [Create(label=label, claims=[statement])])

    assert list(store.database.connection.iterdump()) == before


@pytest.mark.parametrize(("built_in", "label", "description"), [("Q1", "file", "a file on disk")])
def test_merge_with_built_in_refused(tmp_path: Path, built_in: str, label: str, description: str) -> None:
    """
    Arrange: a built-in class and an entity a worker created.
    Act: merge the two.
    Assert: the merge is refused and names the built-in id, and nothing is written.
    """
    store = create_store(tmp_path)
    entity = create_entity(store, label, description, [])
    before = store.log.list_changes()
    with pytest.raises(MergeRefused) as refused:
        store.merger.merge_all([built_in, entity], datetime.now(UTC))
    [(index, why)] = refused.value.failures.items()
    assert (index, type(why), why.entity) == (0, BuiltIn, built_in)
    assert store.log.list_changes() == before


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
    folder = tmp_path / "repo"
    for path, content in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(content)
    database = tmp_path / "atlas.sqlite3"
    build_tools(database).list_inventory(str(folder))
    store = open_store(database)
    [one] = store.statements.find_subjects(Start.PATH, StringValue(value=first))
    other = (
        create_entity(store, label, description, [])
        if second is None
        else store.statements.find_subjects(Start.PATH, StringValue(value=second))[0]
    )
    before = store.log.list_changes()
    with pytest.raises(MergeRefused) as refused:
        store.merger.merge_all([one, other], datetime.now(UTC))
    assert [(type(why), why.entity) for why in refused.value.failures.values()] == [
        (Inventoried, each) for each in ([one] if second is None else [one, other])
    ]
    assert store.log.list_changes() == before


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
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(store.database.path))

    async def call_tool() -> tuple[bool, str]:
        async with Client(build_environment_server()) as client:
            result = await client.call_tool("get_entities", {"entities": [unknown]}, raise_on_error=False)
            return result.is_error, join_text(result.content)

    failed, message = asyncio.run(call_tool())
    assert failed
    assert said in message
    assert unknown in message
