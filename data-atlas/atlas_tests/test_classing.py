from collections.abc import Callable, Mapping

import pytest

from data_atlas.classing import Assign, ClassInfo, classify, lease_entities, list_classes, propose_class
from data_atlas.leases import Counts, LeaseRefused
from data_atlas.linking import Create, Refusal, lease_names, link
from data_atlas.marking import lease_range, mark_range
from data_atlas.questions import answer, list_questions
from data_atlas.store import EntityValue, Start, Store
from data_atlas.supervisor import remaining
from data_atlas.work import NothingOpen

from .conftest import Clock

Atlas = Callable[[Mapping[str, str | bytes]], tuple[Store, str]]


def linked(atlas: Atlas, words: list[str]) -> tuple[Store, str, list[str]]:
    store, source = atlas({"a.md": " ".join(words) + "\n"})
    got = lease_range(store, source)
    mark_range(store, got.id, [f"text={word}" for word in words])
    leased = lease_names(store, source)
    items = leased.items
    results = link(
        store, leased.id, [Create(decision="create", name_items=[each.id], label=each.quotes[0]) for each in items]
    )
    return store, source, [each.entity for each in results if each.entity is not None]


def class_of(store: Store, entity: str) -> list[str]:
    found: list[str] = []
    for each in store.statements(entity):
        match each.value:
            case EntityValue(id=value) if each.property == Start.INSTANCE_OF:
                found.append(value)
            case _:
                pass
    return found


@pytest.mark.parametrize(("size", "labels"), [("1", ["kind a", "kind b"]), ("2", ["kind c", "kind d", "kind e"])])
def test_list_classes_pages_every_class_with_its_status(
    monkeypatch: pytest.MonkeyPatch, atlas: Atlas, size: str, labels: list[str]
) -> None:
    """
    Arrange: the starting classes, proposed classes and a page size.
    Act: list classes, passing each next cursor back until there is none.
    Assert: every class is listed once, each page holds at most the page size, the starting classes are approved
    and the proposed ones proposed.
    """
    monkeypatch.setenv("DATA_ATLAS_PAGE_SIZE", size)
    store, _ = atlas({"a.md": "a\n"})
    made = [propose_class(store, label) for label in labels]
    shown: list[ClassInfo] = []
    cursor = None
    while True:
        page = list_classes(store, cursor)
        assert len(page.items) <= int(size)
        shown.extend(page.items)
        cursor = page.next_cursor
        if cursor is None:
            break
    statuses = {each.id: each.status for each in shown}
    assert len(shown) == len(statuses) == len(made) + 2, f"listed {shown}"
    assert [statuses[each] for each in made] == ["proposed"] * len(made)
    assert {statuses[each] for each in statuses if each not in made} == {"approved"}


@pytest.mark.parametrize(("words", "contexts"), [(["alpha", "beta"], "1"), (["gamma"], "0")])
def test_lease_entities_returns_entities_with_no_class_and_their_contexts(
    monkeypatch: pytest.MonkeyPatch, atlas: Atlas, words: list[str], contexts: str
) -> None:
    """
    Arrange: entities made by the link step, with no class, and a contexts setting.
    Act: lease entities.
    Assert: each entity is returned with its label and at most that many contexts.
    """
    monkeypatch.setenv("DATA_ATLAS_CONTEXTS_PER_ITEM", contexts)
    store, source, made = linked(atlas, words)
    found = lease_entities(store, source).items
    assert sorted(each.id for each in found) == sorted(made), f"leased {found}"
    assert all(len(each.contexts) == int(contexts) for each in found), f"contexts {found}"


@pytest.mark.parametrize(("words", "label"), [(["orders"], "table"), (["amount", "price"], "column")])
def test_classify_adds_instance_of_and_the_entity_leaves_remaining(atlas: Atlas, words: list[str], label: str) -> None:
    """
    Arrange: entities with no class and a proposed class.
    Act: classify each entity with the class.
    Assert: each entity is an instance of the class, and no entity is left in remaining.
    """
    store, source, made = linked(atlas, words)
    kind = propose_class(store, label)
    results = classify(store, lease_entities(store, None).id, [Assign(entity=each, class_=kind) for each in made])
    assert all(each.applied for each in results), f"results {results}"
    assert all(class_of(store, each) == [kind] for each in made)
    assert remaining(store, source).entities == Counts()


@pytest.mark.parametrize(("bad_class", "word"), [("Q999", "first"), ("P1", "second")])
def test_classify_refuses_a_value_that_is_not_a_class_alone(atlas: Atlas, bad_class: str, word: str) -> None:
    """
    Arrange: an entity with no class, an approved class and an id that is not a class.
    Act: classify with both in one call.
    Assert: the good decision is applied and the other is refused with a reason.
    """
    store, _, [made] = linked(atlas, [word])
    results = classify(
        store, lease_entities(store, None).id, [Assign(entity=made, class_=bad_class), Assign(entity=made, class_="Q1")]
    )
    assert [each.applied for each in results] == [False, True], f"results {results}"
    assert class_of(store, made) == ["Q1"]


@pytest.mark.parametrize(("label", "same"), [("Data Table", "data_table"), ("person", "Person")])
def test_propose_class_is_refused_for_a_class_with_the_same_token_form(atlas: Atlas, label: str, same: str) -> None:
    """
    Arrange: a proposed class.
    Act: propose a class whose label has the same token form.
    Assert: the proposal raises Refusal that carries the existing class's id.
    """
    store, _ = atlas({"a.md": "a\n"})
    made = propose_class(store, label)
    with pytest.raises(Refusal) as refused:
        propose_class(store, same)
    assert refused.value.entity == made


@pytest.mark.parametrize(("first", "second"), [("table", "view"), ("metric", "measure")])
def test_a_new_class_does_not_reopen_earlier_assignments(atlas: Atlas, first: str, second: str) -> None:
    """
    Arrange: an entity classified with a class.
    Act: propose a second class and read remaining.
    Assert: the entity is not counted and keeps its class.
    """
    store, source, [made] = linked(atlas, ["thing"])
    kind = propose_class(store, first)
    classify(store, lease_entities(store, None).id, [Assign(entity=made, class_=kind)])
    propose_class(store, second)
    assert remaining(store, source).entities == Counts(), "a new class reopened an assignment"
    assert class_of(store, made) == [kind]


@pytest.mark.parametrize(("proposed", "existing"), [("table kind", "file"), ("folder kind", "directory")])
def test_an_assignment_whose_class_is_merged_is_open_again(atlas: Atlas, proposed: str, existing: str) -> None:
    """
    Arrange: an entity classified with a proposed class.
    Act: answer that the proposed class is an existing class, then read remaining and lease entities.
    Assert: the entity is counted and leased again under its scope.
    """
    store, source, [made] = linked(atlas, ["thing"])
    kind = propose_class(store, proposed)
    classify(store, lease_entities(store, None).id, [Assign(entity=made, class_=kind)])
    [target] = [each.id for each in list_classes(store, None).items if each.label == existing]
    [question] = [each.id for each in list_questions(store, None).items if each.about == kind]
    answer(store, question, target)
    assert remaining(store, source).entities == Counts(open=1), "the merged assignment is not counted"
    assert [each.id for each in lease_entities(store, source).items] == [made]


@pytest.mark.parametrize(("proposed", "existing"), [("datatable", "file"), ("folder", "directory")])
def test_an_answer_that_a_proposed_class_is_an_existing_one_merges_them(
    atlas: Atlas, proposed: str, existing: str
) -> None:
    """
    Arrange: a proposed class with an instance, and an existing class.
    Act: answer the class's question with the existing class.
    Assert: the proposed class redirects to the existing one, its instance is an instance of the existing class, and
    it is no longer listed.
    """
    store, _, [made] = linked(atlas, ["item"])
    kind = propose_class(store, proposed)
    classify(store, lease_entities(store, None).id, [Assign(entity=made, class_=kind)])
    [target] = [each.id for each in list_classes(store, None).items if each.label == existing]
    [question] = [each.id for each in list_questions(store, None).items if each.about == kind]
    answer(store, question, target)
    assert store.redirect_of(kind) == target
    assert class_of(store, made) == [target]
    assert kind not in [each.id for each in list_classes(store, None).items]


@pytest.mark.parametrize("label", ["service", "dataset"])
def test_an_approve_answer_makes_the_proposed_class_approved(atlas: Atlas, label: str) -> None:
    """
    Arrange: a proposed class and its question.
    Act: answer approve.
    Assert: the class is listed as approved and no question is open.
    """
    store, _ = atlas({"a.md": "a\n"})
    kind = propose_class(store, label)
    [question] = list_questions(store, None).items
    answer(store, question.id, "approve")
    assert {each.id: each.status for each in list_classes(store, None).items}[kind] == "approved"
    assert list_questions(store, None).items == []


@pytest.mark.parametrize(("words", "batch"), [(["e1", "e2", "e3"], "2"), (["f1", "f2"], "1")])
def test_leased_entities_are_hidden_until_the_lease_ends(
    monkeypatch: pytest.MonkeyPatch, atlas: Atlas, clock: Clock, words: list[str], batch: str
) -> None:
    """
    Arrange: entities with no class and a batch size smaller than their count.
    Act: lease entities until the lease fails, then move the clock past the lease and lease again.
    Assert: each lease holds at most the batch size, no entity is leased twice while held, and the entities are
    open again after the lease ends.
    """
    monkeypatch.setenv("DATA_ATLAS_BATCH_SIZE", batch)
    store, source, made = linked(atlas, words)
    seen: list[str] = []
    while True:
        try:
            found = lease_entities(store, source).items
        except NothingOpen:
            break
        assert len(found) <= int(batch)
        seen.extend(each.id for each in found)
    assert sorted(seen) == sorted(made), f"leased {seen}"
    clock.now += 601
    assert lease_entities(store, source).items, "entities are not open after the lease ended"


@pytest.mark.parametrize(("word", "kind"), [("unit", "Q1"), ("part", "Q2")])
def test_classify_with_a_lease_that_ended_is_refused_and_stores_nothing(
    atlas: Atlas, clock: Clock, word: str, kind: str
) -> None:
    """
    Arrange: an entity leased by a first caller, whose lease ends, then leased by a second caller.
    Act: the first caller classifies it, then the second caller does.
    Assert: the first call raises LeaseRefused and adds no class; the second is applied.
    """
    store, source, [made] = linked(atlas, [word])
    first = lease_entities(store, source)
    clock.now += 601
    second = lease_entities(store, source)
    with pytest.raises(LeaseRefused):
        classify(store, first.id, [Assign(entity=made, class_=kind)])
    assert class_of(store, made) == []
    assert [each.applied for each in classify(store, second.id, [Assign(entity=made, class_=kind)])] == [True]
