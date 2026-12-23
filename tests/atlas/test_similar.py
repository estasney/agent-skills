import random
import time
from pathlib import Path

import pytest
from sqlalchemy import Engine, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.editing import Create, Terms
from agent_skills_mcp.atlas.mcp import search_entities
from agent_skills_mcp.atlas.names import split_trigrams
from agent_skills_mcp.atlas.records import build_server_agent
from agent_skills_mcp.atlas.refusals import explain_settings
from agent_skills_mcp.atlas.search import find_by_trigrams, search_names
from agent_skills_mcp.atlas.settings import BadRuntimeSettings, SearchSettings, get_variable_name, load_settings

from .reads import search_candidates
from .tools import call_store, find_database, limit_candidates, run_tool
from .writes import create_entity, create_store, rebuild, write_edits, write_merge


def read_index(store: Engine) -> list[tuple[str | int, ...]]:
    name = orm.TrigramName
    with store.begin() as connection:
        return [
            tuple(row)
            for row in connection.execute(
                select(name.entity, name.key, name.size, orm.Trigram.gram)
                .outerjoin_from(orm.Trigram, name, name.id == orm.Trigram.name)
                .order_by(name.entity, name.key, orm.Trigram.gram)
            )
        ]


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        pytest.param("cat", {"  c", " ca", "cat", "at "}, id="word"),
        pytest.param("foo bar", {"  f", " fo", "foo", "oo ", "  b", " ba", "bar", "ar "}, id="two-words"),
        pytest.param("foo|bar", {"  f", " fo", "foo", "oo ", "  b", " ba", "bar", "ar "}, id="other-separator"),
        pytest.param("a", {"  a", " a "}, id="one-letter"),
        pytest.param("cat cat", {"  c", " ca", "cat", "at "}, id="repeated-word"),
        pytest.param("--", set[str](), id="no-word"),
    ],
)
def test_grams_are_those_of_pg_trgm(key: str, expected: set[str]) -> None:
    """
    Arrange: a normalized name.
    Act: take its trigrams.
    Assert: they are the set that show_trgm of PostgreSQL's pg_trgm gives.
    """
    assert split_trigrams(key) == expected


@pytest.mark.parametrize(
    ("sent", "label"),
    [
        ("statuses", "status"),
        ("buses", "bus"),
        ("analyses", "analysis"),
        ("custmoer", "customer"),
        ("orderStatuses", "OrderStatus"),
        ("Kunden", "Kunde"),
        ("заказы", "заказ"),
    ],
)
@pytest.mark.parametrize("other", ["ledger"])
@pytest.mark.parametrize("limit", [10])
def test_a_similar_name_is_found(tmp_path: Path, sent: str, label: str, other: str, limit: int) -> None:
    """
    Arrange: an entity with a name similar to the search, and one with a name that is not.
    Act: search, and look up candidates.
    Assert: both give only the entity with the similar name.
    """
    store = create_store(tmp_path)
    entity = create_entity(store, build_server_agent(), label, label, [])
    create_entity(store, build_server_agent(), other, other, [])

    result = call_store(store, search_names, sent, limit_candidates(limit))

    assert [(each.id, each.match) for each in result] == [(entity, label)]
    assert [each.id for each in call_store(store, search_candidates, sent, limit_candidates(limit))] == [entity]


@pytest.mark.parametrize(("label", "sent"), [("ledger", "invoice"), ("status", "--"), ("status", "ta")])
@pytest.mark.parametrize("limit", [10])
def test_a_name_that_is_not_similar_is_not_found(tmp_path: Path, label: str, sent: str, limit: int) -> None:
    """
    Arrange: an entity whose name shares no trigram with the search and does not contain a word of it of three characters or more.
    Act: search.
    Assert: nothing is found.
    """
    store = create_store(tmp_path)
    create_entity(store, build_server_agent(), label, label, [])

    assert call_store(store, search_names, sent, limit_candidates(limit)) == []


@pytest.mark.parametrize(
    ("threshold", "expected"),
    [
        pytest.param("0.3", ["status", "station"], id="default"),
        pytest.param("0.6", ["status"], id="equal-to-the-similarity"),
        pytest.param("0.61", list[str](), id="above-every-similarity"),
    ],
)
@pytest.mark.parametrize(("labels", "sent"), [(["station", "status"], "statuses")])
@pytest.mark.parametrize("limit", [10])
def test_the_threshold_decides_what_is_similar(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    threshold: str,
    expected: list[str],
    labels: list[str],
    sent: str,
    limit: int,
) -> None:
    """
    Arrange: names that share 6 of 10 and 4 of 13 trigrams with the search, and a threshold.
    Act: search.
    Assert: the names whose similarity is at least the threshold come back, most similar first.
    """
    monkeypatch.setenv("DATA_ATLAS_TRIGRAM_THRESHOLD", threshold)
    store = create_store(tmp_path)
    for label in labels:
        create_entity(store, build_server_agent(), label, label, [])

    result = call_store(store, search_names, sent, limit_candidates(limit))

    assert [each.label for each in result] == expected


@pytest.mark.parametrize(
    "inside",
    [
        {
            "salesorderheader": ["sales", "order", "header"],
            "purchaseorderdetail": ["purchase", "order", "detail"],
            "orderstatuscode": ["order", "status", "code"],
            "customeraddresstype": ["customer", "address", "type"],
            "productcategoryid": ["product", "category"],
            "productsubcategory": ["product", "sub", "category"],
            "employeedepartmenthistory": ["employee", "department", "history"],
            "billofmaterials": ["bill", "materials"],
            "shipmethodrate": ["ship", "method", "rate"],
            "currencyexchangerate": ["currency", "exchange", "rate"],
            "workorderrouting": ["work", "order", "routing"],
            "creditcardnumber": ["credit", "card", "number"],
            "lastmodifieddate": ["last", "modified", "date"],
            "transactionhistoryarchive": ["transaction", "history", "archive"],
        }
    ],
)
@pytest.mark.parametrize("limit", [10])
def test_a_word_inside_a_joined_name_finds_it(tmp_path: Path, inside: dict[str, list[str]], limit: int) -> None:
    """
    Arrange: an atlas of joined lowercase names.
    Act: search for each word inside each name.
    Assert: every search finds the name.
    """
    store = create_store(tmp_path)
    for label in inside:
        create_entity(store, build_server_agent(), label, label, [])

    missed = [
        (word, label)
        for label, words in inside.items()
        for word in words
        if label not in [each.label for each in call_store(store, search_names, word, limit_candidates(limit))]
    ]

    assert missed == []


@pytest.mark.parametrize(
    ("labels", "sent", "expected"),
    [(["ordre", "salesorderheader", "purchaseorderdetail"], "order", {"salesorderheader", "purchaseorderdetail"})],
)
@pytest.mark.parametrize("limit", [10])
def test_names_that_contain_the_search_come_before_similar_names(
    tmp_path: Path, labels: list[str], sent: str, expected: set[str], limit: int
) -> None:
    """
    Arrange: names that contain the search, below the threshold, and a name of a lower id that is more similar to it.
    Act: search.
    Assert: the names that contain the search come first, then the similar name.
    """
    store = create_store(tmp_path)
    ids = [create_entity(store, build_server_agent(), label, label, []) for label in labels]

    result = [each.label for each in call_store(store, search_names, sent, limit_candidates(limit))]

    assert call_store(store, find_by_trigrams, sent, load_settings(SearchSettings).trigram_threshold) == [
        (ids[0], labels[0])
    ]
    assert {*result[: len(expected)]} == expected
    assert result[len(expected) :] == [labels[0]]


@pytest.mark.parametrize("labels", [["statusx", "statusy"], ["statusy", "statusx"]])
@pytest.mark.parametrize("sent", ["statuses"])
@pytest.mark.parametrize("limit", [10])
def test_equally_similar_names_come_lowest_id_first(tmp_path: Path, labels: list[str], sent: str, limit: int) -> None:
    """
    Arrange: names that are equally similar to the search.
    Act: search.
    Assert: they come back lowest id first.
    """
    store = create_store(tmp_path)
    ids = [create_entity(store, build_server_agent(), label, label, []) for label in labels]

    assert [each.id for each in call_store(store, search_names, sent, limit_candidates(limit))] == ids


@pytest.mark.parametrize(
    ("names", "sent"), [(["cusp", "stomp", "omen", "merit"], "customer"), (["stomp", "tusk", "uses"], "statuses")]
)
@pytest.mark.parametrize("limit", [10])
def test_trigrams_of_two_names_are_not_added_up(tmp_path: Path, names: list[str], sent: str, limit: int) -> None:
    """
    Arrange: an entity whose names together, but none alone, share enough trigrams with the search.
    Act: search.
    Assert: the entity is not found.
    """
    store = create_store(tmp_path)
    create_entity(store, build_server_agent(), names[0], names[0], names[1:])
    wanted = split_trigrams(sent)
    together = {gram for name in names for gram in split_trigrams(name)}

    assert len(wanted & together) / len(wanted) >= load_settings(SearchSettings).trigram_threshold
    assert call_store(store, search_names, sent, limit_candidates(limit)) == []


@pytest.mark.parametrize(("names", "sent"), [(["station", "status"], "statuses")])
@pytest.mark.parametrize("limit", [10])
def test_the_most_similar_name_of_an_entity_is_the_match(
    tmp_path: Path, names: list[str], sent: str, limit: int
) -> None:
    """
    Arrange: an entity with two names similar to the search.
    Act: search.
    Assert: the entity comes back once, with the more similar name.
    """
    store = create_store(tmp_path)
    entity = create_entity(store, build_server_agent(), names[0], names[0], names[1:])

    assert [(each.id, each.match) for each in call_store(store, search_names, sent, limit_candidates(limit))] == [
        (entity, names[1])
    ]


@pytest.mark.parametrize("value", ["0", "-1", "1.01", "nan", "some"])
@pytest.mark.parametrize(("name", "sent"), [("DATA_ATLAS_TRIGRAM_THRESHOLD", "status")])
@pytest.mark.parametrize("accepted", ["a number above 0 and at most 1"])
def test_a_bad_threshold_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str, name: str, sent: str, accepted: str
) -> None:
    """
    Arrange: a threshold that is not a number above 0 and at most 1.
    Act: search.
    Assert: the call is refused, and the plain-language line names the setting, the value and what is accepted.
    """
    store = create_store(tmp_path)
    monkeypatch.setenv(name, value)

    with pytest.raises(BadRuntimeSettings) as error:
        run_tool(find_database(store), search_entities, sent)

    [problem] = explain_settings(error.value, get_variable_name)
    assert (problem.name, problem.accepted) == (name, accepted)
    assert value in problem.sent


@pytest.mark.parametrize(
    ("names", "added", "other"),
    [(["status", "state"], "station", ["ledger", "status"])],
)
def test_the_index_follows_the_change_log(tmp_path: Path, names: list[str], added: str, other: list[str]) -> None:
    """
    Arrange: entities whose names were added and merged.
    Act: rebuild the projections from the change log.
    Assert: the trigrams are the same as before, and are those of the names that are left.
    """
    store = create_store(tmp_path)
    kept, gone = (
        create_entity(store, build_server_agent(), names[0], names[0], names[1:]),
        create_entity(store, build_server_agent(), other[0], other[0], other[1:]),
    )
    write_edits(store, build_server_agent(), [Terms(entity=kept, add_aliases=[added])])
    write_merge(store, build_server_agent(), frozenset({kept, gone}))
    before = read_index(store)

    rebuild(store)

    assert read_index(store) == before
    left = {*names, added, *other}
    assert [row for row in before if row[0] in {kept, gone, None}] == [
        (kept, name, len(split_trigrams(name)), gram) for name in sorted(left) for gram in sorted(split_trigrams(name))
    ]


def generate_names(seed: int, count: int) -> list[str]:
    source = random.Random(seed)
    words = [
        "customer",
        "account",
        "order",
        "invoice",
        "payment",
        "ledger",
        "posting",
        "product",
        "shipment",
        "address",
        "region",
        "currency",
        "supplier",
        "contract",
        "status",
        "analysis",
    ]
    ends = [
        "id",
        "name",
        "code",
        "type",
        "date",
        "amount",
        "total",
        "count",
        "flag",
        "key",
        "hash",
        "source",
        "target",
        "version",
        "owner",
    ]
    return ["_".join([*source.sample(words, 2), source.choice(ends), str(number)]) for number in range(count)]


@pytest.fixture(name="large", scope="module")
def create_large_store(tmp_path_factory: pytest.TempPathFactory) -> Engine:
    store = create_store(tmp_path_factory.mktemp("large"))
    names = generate_names(7, 100_000)
    write_edits(
        store,
        build_server_agent(),
        [
            Create(label=names[at], description=names[at], aliases=names[at + 1 : at + 10])
            for at in range(0, len(names), 10)
        ],
    )
    return store


@pytest.mark.parametrize("seconds", [1.0])
@pytest.mark.parametrize(
    ("sent", "count"),
    [
        pytest.param("custmoer_acount", 10, id="misspelled"),
        pytest.param("paymentledgerposting", 10, id="joined-words"),
        pytest.param("customer_account_statuses_identifier", 10, id="long"),
        pytest.param("ustome", 10, id="inside-many-names"),
        pytest.param("zyzzyva", 0, id="nothing-similar"),
    ],
)
@pytest.mark.parametrize("limit", [10])
def test_one_search_of_100_000_terms_is_fast(large: Engine, sent: str, count: int, seconds: float, limit: int) -> None:
    """
    Arrange: an atlas of 100,000 generated terms, and a name that none of them equals.
    Act: search for the name once.
    Assert: the search ends within the time, with as many entities as the limit or none.
    """
    began = time.perf_counter()

    result = call_store(large, search_names, sent, limit_candidates(limit))

    assert time.perf_counter() - began < seconds
    assert len(result) == count


@pytest.mark.parametrize(("seed", "count", "each"), [(7, 300, 10)])
@pytest.mark.parametrize(
    ("sent", "total", "expected"),
    [
        (
            "custmoer_acount",
            3,
            [
                ("Q22", "customer account hash 199"),
                ("Q24", "customer account date 214"),
                ("Q23", "address customer count 204"),
            ],
        ),
        (
            "ledger posting name",
            12,
            [
                ("Q4", "posting ledger name 16"),
                ("Q20", "ledger posting owner 173"),
                ("Q13", "ledger posting target 105"),
                ("Q3", "posting customer name 4"),
                ("Q3", "contract posting name 5"),
                ("Q17", "payment posting name 146"),
            ],
        ),
    ],
)
def test_similar_names_have_the_order_of_the_version_before_sqlalchemy(
    tmp_path: Path, seed: int, count: int, each: int, sent: str, total: int, expected: list[tuple[str, str]]
) -> None:
    """
    Arrange: generated names, and the first results that the version before SQLAlchemy gave for them.
    Act: search by trigrams.
    Assert: the names and their order are the same.
    """
    store = create_store(tmp_path)
    names = generate_names(seed, count)
    write_edits(
        store,
        build_server_agent(),
        [
            Create(label=names[at], description=names[at], aliases=names[at + 1 : at + each])
            for at in range(0, count, each)
        ],
    )

    found = call_store(store, find_by_trigrams, sent, load_settings(SearchSettings).trigram_threshold)

    assert (len(found), found[: len(expected)]) == (total, expected)
