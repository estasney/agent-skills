from collections.abc import Callable, Mapping

import pytest

from data_atlas.leases import Counts, Lease, LeaseRefused
from data_atlas.linking import Create, Link, NameItem, Refusal, ask_user, lease_names, link
from data_atlas.marking import lease_range, mark_range
from data_atlas.questions import answer, list_questions
from data_atlas.store import Create as Made
from data_atlas.store import Store, server_agent
from data_atlas.supervisor import remaining
from data_atlas.work import NothingOpen

from .conftest import Clock

Atlas = Callable[[Mapping[str, str | bytes]], tuple[Store, str]]


def marked(atlas: Atlas, files: dict[str, list[str]]) -> tuple[Store, str]:
    store, source = atlas({path: " ".join(words) + "\n" for path, words in files.items()})
    while True:
        try:
            got = lease_range(store, source)
        except NothingOpen:
            return store, source
        mark_range(store, got.id, [f"text={word}" for word in files[got.items.path]])


def entity(store: Store, label: str, aliases: list[str]) -> str:
    [made] = store.write(server_agent(), [Made(label=label, aliases=aliases)])
    return made


def created(store: Store, leased: Lease[list[NameItem]], label: str) -> str:
    [result] = link(
        store, leased.id, [Create(decision="create", name_items=[each.id for each in leased.items], label=label)]
    )
    assert result.applied and result.entity is not None, f"create refused: {result}"
    return result.entity


@pytest.mark.parametrize(
    ("files", "groups"),
    [
        ({"a.md": ["customer_id", "Customer"], "b.py": ["customerId"]}, [["customer_id", "customerId"], ["Customer"]]),
        ({"a.md": ["order", "ORDER_TOTAL"], "b.md": ["orderTotal"]}, [["order"], ["ORDER_TOTAL", "orderTotal"]]),
    ],
)
def test_mentions_with_equal_token_forms_form_one_name_item(
    atlas: Atlas, files: dict[str, list[str]], groups: list[list[str]]
) -> None:
    """
    Arrange: marked texts whose mentions share token forms across files.
    Act: lease name items.
    Assert: each name item holds the quotes of one token form, with its mention count.
    """
    store, source = marked(atlas, files)
    leased = lease_names(store, source)
    items = leased.items
    assert sorted(sorted(each.quotes) for each in items) == sorted(sorted(each) for each in groups), f"items {items}"
    assert all(each.mentions == len(each.quotes) for each in items), f"mention counts {items}"


@pytest.mark.parametrize(
    ("names", "quote", "first"),
    [
        ({"customer id": [], "customer name": ["client name"]}, "customerId", "customer id"),
        ({"order lines": [], "order total": ["sum"]}, "ORDER_TOTAL", "order total"),
    ],
)
def test_candidates_rank_an_equal_token_form_first(
    atlas: Atlas, names: dict[str, list[str]], quote: str, first: str
) -> None:
    """
    Arrange: entities whose names share words with a mention, one of them with the mention's token form.
    Act: lease the name item.
    Assert: the entity with the equal token form is the first candidate, and the others follow.
    """
    store, source = marked(atlas, {"a.md": [quote]})
    made = {label: entity(store, label, aliases) for label, aliases in names.items()}
    leased = lease_names(store, source)
    [item] = leased.items
    assert item.candidates[0].id == made[first], f"candidates {item.candidates}"
    assert {each.id for each in item.candidates} == set(made.values()), f"candidates {item.candidates}"


@pytest.mark.parametrize(("limit", "count"), [("1", 1), ("2", 2)])
def test_candidates_are_limited_by_the_setting(
    monkeypatch: pytest.MonkeyPatch, atlas: Atlas, limit: str, count: int
) -> None:
    """
    Arrange: three entities that match a mention and a candidate limit.
    Act: lease the name item.
    Assert: it has at most that many candidates.
    """
    monkeypatch.setenv("DATA_ATLAS_MAX_CANDIDATES", limit)
    store, source = marked(atlas, {"a.md": ["account"]})
    for label in ("account", "account id", "account name"):
        entity(store, label, [])
    leased = lease_names(store, source)
    [item] = leased.items
    assert len(item.candidates) == count, f"candidates {item.candidates}"


@pytest.mark.parametrize(
    ("words", "label", "aliases"),
    [
        (["customer_id", "customerId"], "customer id", []),
        (["cust_no"], "customer number", ["cust_no"]),
    ],
)
def test_link_stores_each_mention_and_adds_quotes_that_are_not_names(
    atlas: Atlas, words: list[str], label: str, aliases: list[str]
) -> None:
    """
    Arrange: an entity and a name item of mentions that name it.
    Act: link the name item to the entity.
    Assert: each mention is stored on the entity, each quote whose token form is not a name becomes an alias, and
    no name item is left.
    """
    store, source = marked(atlas, {"a.md": words})
    made = entity(store, label, [])
    leased = lease_names(store, source)
    [item] = leased.items
    [result] = link(store, leased.id, [Link(decision="link", name_items=[item.id], entity=made)])
    assert result.applied and result.entity == made, f"result {result}"
    assert sorted(each.quote for each in store.mentions(made)) == sorted(words), "mentions not stored"
    assert store.aliases(made) == aliases, f"aliases {store.aliases(made)}"
    assert remaining(store, source).names == Counts(), "the name item is still open"


@pytest.mark.parametrize(
    ("files", "label"),
    [
        ({"a.md": ["cust_id", "client_no"]}, "customer"),
        ({"a.md": ["ord"], "b.md": ["order_ref"]}, "order"),
    ],
)
def test_create_makes_one_entity_for_all_listed_name_items(
    atlas: Atlas, files: dict[str, list[str]], label: str
) -> None:
    """
    Arrange: several name items that name one thing.
    Act: create one entity for all of them with the thing's common name.
    Assert: one entity has the label, every quote as an alias, and every mention.
    """
    store, source = marked(atlas, files)
    leased = lease_names(store, source)
    items = leased.items
    made = created(store, leased, label)
    quotes = sorted(quote for each in items for quote in each.quotes)
    assert store.label(made) == label
    assert sorted(store.aliases(made)) == quotes, f"aliases {store.aliases(made)}"
    assert sorted(each.quote for each in store.mentions(made)) == quotes, "mentions not stored"


@pytest.mark.parametrize(
    ("existing", "quote", "label"),
    [("Customer ID", "customer_id", "client"), ("order total", "amount", "orderTotal")],
)
def test_create_is_refused_when_a_name_has_the_same_token_form(
    atlas: Atlas, existing: str, quote: str, label: str
) -> None:
    """
    Arrange: an entity with a name, and a name item whose quote or chosen label has that name's token form.
    Act: create an entity for the name item.
    Assert: the create is refused, its result gives the existing entity's id, and no entity is made.
    """
    store, source = marked(atlas, {"a.md": [quote]})
    made = entity(store, existing, [])
    count = len(store.entities())
    leased = lease_names(store, source)
    [item] = leased.items
    [result] = link(store, leased.id, [Create(decision="create", name_items=[item.id], label=label)])
    assert not result.applied and result.entity == made, f"result {result}"
    assert len(store.entities()) == count, "a refused create made an entity"


@pytest.mark.parametrize(("good", "bad"), [("alpha", "N999"), ("beta", "X1")])
def test_each_decision_is_applied_or_refused_alone(atlas: Atlas, good: str, bad: str) -> None:
    """
    Arrange: a name item and a name item id that does not exist.
    Act: send one create for each in one call.
    Assert: the first is applied and the second is refused with a reason.
    """
    store, source = marked(atlas, {"a.md": [good]})
    leased = lease_names(store, source)
    [item] = leased.items
    results = link(
        store,
        leased.id,
        [
            Create(decision="create", name_items=[item.id], label=good),
            Create(decision="create", name_items=[bad], label=f"{good} two"),
        ],
    )
    assert [each.applied for each in results] == [True, False], f"results {results}"
    assert results[1].reason is not None and bad in results[1].reason, f"reason {results[1].reason}"


@pytest.mark.parametrize(("word", "label"), [("gamma", "gamma thing"), ("delta", "delta")])
def test_a_decision_sent_again_returns_the_same_result(atlas: Atlas, word: str, label: str) -> None:
    """
    Arrange: a name item already created as an entity.
    Act: send the same create again, and a link to that entity.
    Assert: both return the entity as applied, and no second entity is made.
    """
    store, source = marked(atlas, {"a.md": [word]})
    leased = lease_names(store, source)
    [item] = leased.items
    made = created(store, leased, label)
    count = len(store.entities())
    again = link(
        store,
        leased.id,
        [
            Create(decision="create", name_items=[item.id], label=label),
            Link(decision="link", name_items=[item.id], entity=made),
        ],
    )
    assert [(each.applied, each.entity) for each in again] == [(True, made), (True, made)], f"results {again}"
    assert len(store.entities()) == count, "a repeated decision made an entity"


@pytest.mark.parametrize(("word", "later"), [("invoice", "invoice id"), ("ledger", "ledger entry")])
def test_a_new_entity_that_would_be_a_candidate_makes_the_decision_stale(atlas: Atlas, word: str, later: str) -> None:
    """
    Arrange: a name item linked by a create, then a new entity whose name matches it.
    Act: read remaining and lease name items.
    Assert: the decision is open again: remaining counts it and the lease returns the name item with the new entity
    as a candidate.
    """
    store, source = marked(atlas, {"a.md": [word]})
    leased = lease_names(store, source)
    [item] = leased.items
    created(store, leased, word)
    assert remaining(store, source).names == Counts()
    newer = entity(store, later, [])
    assert remaining(store, source).names == Counts(open=1), "the stale decision is not counted"
    leased = lease_names(store, source)
    [again] = leased.items
    assert again.id == item.id and newer in [each.id for each in again.candidates], f"leased {again}"


@pytest.mark.parametrize(("words", "batch"), [(["a1", "b2", "c3"], "2"), (["x", "y"], "1")])
def test_leased_name_items_are_hidden_until_the_lease_ends(
    monkeypatch: pytest.MonkeyPatch, atlas: Atlas, clock: Clock, words: list[str], batch: str
) -> None:
    """
    Arrange: marked mentions with distinct token forms and a batch size smaller than their count.
    Act: lease name items until the lease fails, then move the clock past the lease and lease again.
    Assert: each lease holds at most the batch size, no name item is leased twice while held, and after the lease
    ends the items are open again.
    """
    monkeypatch.setenv("DATA_ATLAS_BATCH_SIZE", batch)
    store, source = marked(atlas, {"a.md": words})
    seen: list[str] = []
    while True:
        try:
            leased = lease_names(store, source)
            found = leased.items
        except NothingOpen:
            break
        assert len(found) <= int(batch), f"lease of {len(found)} items"
        seen.extend(each.id for each in found)
    assert sorted(seen) == sorted(set(seen)) and len(seen) == len(words), f"leased {seen}"
    clock.now += 601
    assert lease_names(store, source).items, "items are not open after the lease ended"


@pytest.mark.parametrize(("first", "second"), [("product_code", "productCode"), ("SKU", "sku")])
def test_candidates_come_from_the_whole_database(atlas: Atlas, first: str, second: str) -> None:
    """
    Arrange: an entity made from a name item in one source, and a mention of the same name in a second source.
    Act: lease the second source's name items.
    Assert: the entity from the first source is a candidate.
    """
    one, one_source = marked(atlas, {"a.md": [first]})
    leased = lease_names(one, one_source)
    made = created(one, leased, first)
    two, two_source = marked(atlas, {"b.md": [second]})
    leased = lease_names(two, two_source)
    [other] = leased.items
    assert made in [each.id for each in other.candidates], f"candidates {other.candidates}"


@pytest.mark.parametrize(("chars", "text", "expected"), [("2", "aa key bb\n", "a key b"), ("0", "x key y\n", "key")])
def test_contexts_are_read_from_the_stored_text_around_each_mention(
    monkeypatch: pytest.MonkeyPatch, atlas: Atlas, chars: str, text: str, expected: str
) -> None:
    """
    Arrange: a context length setting and a marked mention.
    Act: lease its name item.
    Assert: its context is the stored text that many code points before and after the mention.
    """
    monkeypatch.setenv("DATA_ATLAS_CONTEXT_CHARS", chars)
    store, source = atlas({"a.md": text})
    got = lease_range(store, source)
    mark_range(store, got.id, ["text=key"])
    leased = lease_names(store, source)
    [item] = leased.items
    assert item.contexts == [expected], f"contexts {item.contexts}"


@pytest.mark.parametrize(("word", "other"), [("vendor", "vendor id"), ("site", "site code")])
def test_ask_user_puts_a_name_item_to_the_user_and_the_answer_links_it(atlas: Atlas, word: str, other: str) -> None:
    """
    Arrange: a name item with one candidate entity.
    Act: ask the user about it, then answer with the candidate.
    Assert: the question offers the candidate, a new entity and no thing; the item waits and is not counted while
    asked; after the answer its mention is on the candidate.
    """
    store, source = marked(atlas, {"a.md": [word]})
    made = entity(store, other, [])
    leased = lease_names(store, source)
    [item] = leased.items
    question = ask_user(store, item.id)
    [shown] = list_questions(store, None).items
    assert [each.id for each in shown.options] == [made, "new", "none"], f"options {shown.options}"
    assert remaining(store, source).names == Counts(), "an asked item is counted"
    answer(store, question, made)
    assert [each.quote for each in store.mentions(made)] == [word], "the answer did not link the mention"


@pytest.mark.parametrize(("word", "option"), [("thing_a", "none"), ("thing_b", "new")])
def test_an_answer_of_no_thing_or_a_new_entity_closes_the_name_item(atlas: Atlas, word: str, option: str) -> None:
    """
    Arrange: a name item put to the user.
    Act: answer with no thing or with a new entity.
    Assert: the question is closed and the name item is not counted; a new entity has the quote as label.
    """
    store, source = marked(atlas, {"a.md": [word]})
    leased = lease_names(store, source)
    [item] = leased.items
    question = ask_user(store, item.id)
    answer(store, question, option)
    assert list_questions(store, None).items == []
    assert remaining(store, source).names == Counts()
    labelled = [each for each in store.entities() if store.label(each) == word]
    assert len(labelled) == (1 if option == "new" else 0), f"entities labelled {word}: {labelled}"


@pytest.mark.parametrize(("option", "word"), [("maybe", "omega"), ("Q999", "sigma")])
def test_an_answer_outside_the_options_is_refused(atlas: Atlas, option: str, word: str) -> None:
    """
    Arrange: a name item put to the user.
    Act: answer with an option the question does not have.
    Assert: the answer raises Refusal and the question stays open.
    """
    store, source = marked(atlas, {"a.md": [word]})
    leased = lease_names(store, source)
    [item] = leased.items
    question = ask_user(store, item.id)
    with pytest.raises(Refusal):
        answer(store, question, option)
    assert [each.id for each in list_questions(store, None).items] == [question]


@pytest.mark.parametrize("files", [{"a.md": []}, {"b.md": [], "c.md": []}])
def test_lease_names_fails_when_nothing_is_open(atlas: Atlas, files: dict[str, list[str]]) -> None:
    """
    Arrange: marked texts with no mentions.
    Act: lease name items.
    Assert: the lease raises NothingOpen.
    """
    store, source = marked(atlas, files)
    with pytest.raises(NothingOpen):
        lease_names(store, source)


@pytest.mark.parametrize(("word", "label"), [("route", "route"), ("node_id", "node")])
def test_link_with_a_lease_that_ended_is_refused_and_stores_nothing(
    atlas: Atlas, clock: Clock, word: str, label: str
) -> None:
    """
    Arrange: a name item leased by a first caller, whose lease ends, then leased by a second caller.
    Act: the first caller sends a create, then the second caller sends one.
    Assert: the first call raises LeaseRefused and makes no entity; the second is applied.
    """
    store, source = marked(atlas, {"a.md": [word]})
    first = lease_names(store, source)
    clock.now += 601
    second = lease_names(store, source)
    count = len(store.entities())
    with pytest.raises(LeaseRefused):
        link(store, first.id, [Create(decision="create", name_items=[first.items[0].id], label=label)])
    assert len(store.entities()) == count, "a refused lease made an entity"
    assert created(store, second, label) in store.entities()


@pytest.mark.parametrize(("words", "batch"), [(["p1", "p2"], "1"), (["q1", "q2", "q3"], "2")])
def test_a_decision_on_a_name_item_outside_the_lease_is_refused_alone(
    monkeypatch: pytest.MonkeyPatch, atlas: Atlas, words: list[str], batch: str
) -> None:
    """
    Arrange: two leases that hold different name items.
    Act: send, with the first lease, one decision on its own item and one on an item of the second lease.
    Assert: the first decision is applied and the second is refused.
    """
    monkeypatch.setenv("DATA_ATLAS_BATCH_SIZE", batch)
    store, source = marked(atlas, {"a.md": words})
    first = lease_names(store, source)
    second = lease_names(store, source)
    results = link(
        store,
        first.id,
        [
            Create(decision="create", name_items=[first.items[0].id], label="mine"),
            Create(decision="create", name_items=[second.items[0].id], label="theirs"),
        ],
    )
    assert [each.applied for each in results] == [True, False], f"results {results}"
