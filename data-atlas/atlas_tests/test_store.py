import itertools
import multiprocessing
import os
import signal
import sqlite3
import subprocess
import sys
import time
import typing
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from multiprocessing.context import SpawnContext
from pathlib import Path, PurePosixPath

import pytest
import rdflib
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from rdflib import Literal, URIRef
from rdflib.compare import isomorphic
from rdflib.namespace import PROV, RDF, RDFS

from data_atlas.atlas import Atlas
from data_atlas.database import ForeignDatabase
from data_atlas.editing import Create, EmptyEntity, UnknownStatement, Update
from data_atlas.export import wikibase
from data_atlas.inventory import Reason, Row
from data_atlas.log import UnknownEntity
from data_atlas.ownership import application_id
from data_atlas.records import (
    Agent,
    Change,
    Claim,
    DateTimeValue,
    DecimalValue,
    EntityValue,
    Statement,
    StringValue,
    server_agent,
)
from data_atlas.refusals import explain_settings
from data_atlas.settings import BadSettings, DatabaseSettings, load_settings
from data_atlas.tagging import Tag
from data_atlas.vocabulary import Start, in_scope

from .commands import open_store, survey, tag
from .reads import (
    Entity,
    Ref,
    Step,
    apply_edits,
    list_inside,
    read_entity,
    read_history,
    read_scopes,
    rebuild,
    write_edits,
)

type Scalar = StringValue | DecimalValue | DateTimeValue
type Value = EntityValue | Scalar


def person() -> Agent:
    return Agent(kind="Person", name="tester")


def base_iri() -> str:
    return "urn:test:"


def fresh(folder: Path) -> Atlas:
    return open_store(folder / "atlas.sqlite3", base=base_iri())


def generated_folder(factory: pytest.TempPathFactory) -> Path:
    return factory.mktemp("generated")


def generated(factory: pytest.TempPathFactory) -> Atlas:
    return fresh(generated_folder(factory))


def reference_for(store: Atlas, material: str) -> frozenset[str]:
    return frozenset({store.log.reference(person(), material)})


def claim(prop: str, value: Value, references: frozenset[str]) -> Claim:
    return Claim(property=prop, value=value, references=references)


def emptied(store: Atlas, entity: str) -> None:
    write_edits(
        store, person(), [Update(entity=entity, remove=[each.id for each in store.statements.statements(entity)])]
    )


def repository(tmp_path: Path, files: dict[str, str]) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    return tmp_path / "atlas.sqlite3", repo


def spawned() -> SpawnContext:
    return multiprocessing.get_context("spawn")


@pytest.mark.parametrize(
    "expected",
    [
        [
            ("P1", "instance of"),
            ("P2", "subclass of"),
            ("P3", "part of"),
            ("P4", "path"),
            ("P5", "content hash"),
            ("P6", "location"),
            ("P7", "inventory reason"),
            ("Q1", "file"),
            ("Q2", "directory"),
        ]
    ],
)
def test_starting_properties_and_classes(tmp_path: Path, expected: list[tuple[str, str]]) -> None:
    """
    Arrange: a new store.
    Act: read its entities.
    Assert: it holds the seven starting properties and the two starting classes, with their labels, and none is
    removed.
    """
    store = fresh(tmp_path)
    assert [(entity, store.terms.label(entity)) for entity in store.log.entities()] == expected
    assert [start.value for start in Start] == store.log.entities()
    assert not any(store.entities.removed(entity) for entity in store.log.entities())


def stamped(path: Path) -> int:
    with sqlite3.connect(path) as connection:
        return int(connection.execute("PRAGMA application_id").fetchone()[0])


def other_program(path: Path, statements: list[str]) -> None:
    connection = sqlite3.connect(path, isolation_level=None)
    for statement in statements:
        connection.execute(statement)
    connection.close()


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_new_store_is_stamped_as_data_atlas(tmp_path: Path, name: str) -> None:
    """
    Arrange: no database file.
    Act: create a store.
    Assert: the file carries the Data Atlas application id.
    """
    open_store(tmp_path / name).database.close()

    assert stamped(tmp_path / name) == application_id()


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize(
    "statements",
    [
        pytest.param(["CREATE TABLE notes (body TEXT)"], id="tables, no application id"),
        pytest.param(["CREATE TABLE setting (name TEXT PRIMARY KEY, value TEXT)"], id="a table named like ours"),
        pytest.param(
            [
                "CREATE TABLE setting (name TEXT PRIMARY KEY, value TEXT)",
                "INSERT INTO setting VALUES ('base', 'urn:x:')",
            ],
            id="a base setting that is not Data Atlas",
        ),
        pytest.param(
            [
                "CREATE TABLE setting (name TEXT PRIMARY KEY, value TEXT)",
                "INSERT INTO setting VALUES ('mode', 'urn:data-atlas:')",
            ],
            id="a Data Atlas value under another setting",
        ),
        pytest.param(
            ["PRAGMA application_id = 1196444487", "CREATE TABLE features (id INTEGER)"], id="tables, other id"
        ),
        pytest.param(["PRAGMA application_id = 252006673"], id="other id, no tables"),
    ],
)
def test_database_of_another_program_is_refused_and_unchanged(tmp_path: Path, name: str, statements: list[str]) -> None:
    """
    Arrange: a SQLite file that another program made: tables without the Data Atlas application id, or another
    program's application id.
    Act: open it as a store.
    Assert: the open raises ForeignDatabase that names the file, and the file's bytes are unchanged.
    """
    path = tmp_path / name
    other_program(path, statements)
    before = path.read_bytes()

    with pytest.raises(ForeignDatabase, match=str(path)):
        open_store(path)

    assert path.read_bytes() == before


def opened_or_refused(path: Path) -> str | None:
    try:
        open_store(path).database.close()
    except ForeignDatabase as error:
        return str(error)
    return None


@pytest.mark.parametrize(("paths", "openers"), [(20, 6)])
def test_parallel_openers_of_a_new_path_are_never_refused(tmp_path: Path, paths: int, openers: int) -> None:
    """
    Arrange: new database paths, and several openers for each path.
    Act: open each path from all of its openers at the same time.
    Assert: no opener is refused, and each path holds one stamped store with the starting entities once.
    """
    with ThreadPoolExecutor(openers) as pool:
        refusals = [
            each
            for index in range(paths)
            for each in pool.map(opened_or_refused, [tmp_path / f"{index}.sqlite3"] * openers)
            if each is not None
        ]

    assert refusals == []
    assert {stamped(tmp_path / f"{index}.sqlite3") for index in range(paths)} == {application_id()}
    assert {len(open_store(tmp_path / f"{index}.sqlite3").log.log()) for index in range(paths)} == {len(Start)}


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize("label", ["kept"])
def test_unstamped_data_atlas_database_is_stamped_and_kept(tmp_path: Path, name: str, label: str) -> None:
    """
    Arrange: a store with an entity, then its application id cleared, as the code before the stamp made it.
    Act: open it as a store.
    Assert: it opens with the same base and entities, and now carries the Data Atlas application id.
    """
    path = tmp_path / name
    store = open_store(path)
    entity = write_edits(store, person(), [Create(label=label)])[0]
    base = store.database.base
    store.database.close()
    other_program(path, ["PRAGMA application_id = 0"])

    again = open_store(path)

    assert (again.database.base, again.terms.label(entity)) == (base, label)
    assert stamped(path) == application_id()


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
@pytest.mark.parametrize("statements", [pytest.param([], id="empty file"), pytest.param(["VACUUM"], id="no tables")])
def test_empty_database_becomes_a_store(tmp_path: Path, name: str, statements: list[str]) -> None:
    """
    Arrange: a SQLite file with no tables and no application id.
    Act: open it as a store.
    Assert: the store is created in it, with the starting entities and the Data Atlas application id.
    """
    path = tmp_path / name
    other_program(path, statements)

    store = open_store(path)

    assert store.log.entities() == [start.value for start in Start]
    assert stamped(path) == application_id()


@pytest.mark.parametrize("other_base", ["urn:other:", "https://example.org/atlas/"])
def test_reopen_keeps_base_and_creates_nothing(tmp_path: Path, other_base: str) -> None:
    """
    Arrange: a store created with the default base IRI.
    Act: open it again and pass a different base IRI.
    Assert: the base IRI is unchanged, and no new changes are written.
    """
    store = open_store(tmp_path / "atlas.sqlite3")
    base = store.database.base
    store.database.close()
    again = open_store(tmp_path / "atlas.sqlite3", base=other_base)
    assert again.database.base == base
    assert len(again.log.log()) == len(Start)


@pytest.mark.parametrize(
    ("folders", "prefix", "suffix"),
    [
        pytest.param(["a", "b", "c"], "urn:data-atlas:", ":", id="siblings"),
        pytest.param(["x", "x/y"], "urn:data-atlas:", ":", id="nested"),
    ],
)
def test_default_base_differs_per_store(tmp_path: Path, folders: list[str], prefix: str, suffix: str) -> None:
    """
    Arrange: several new stores with the default base IRI.
    Act: read each base IRI.
    Assert: they all differ, and each has the form urn:data-atlas:<id>:.
    """
    bases = [open_store(tmp_path / folder / "atlas.sqlite3").database.base for folder in folders]
    assert len(set(bases)) == len(folders)
    assert all(base.startswith(prefix) and base.endswith(suffix) for base in bases)


@pytest.mark.parametrize(
    ("label", "value", "material"),
    [pytest.param("thing", "a", "file:///a", id="labelled"), pytest.param(None, "b/c", "file:///b", id="unlabelled")],
)
def test_later_changes_keep_earlier_history(tmp_path: Path, label: str | None, value: str, material: str) -> None:
    """
    Arrange: an entity with a statement.
    Act: remove its statement, and add it back.
    Assert: each history step read after a change is still the same after every later change, and the log only grows.
    """
    store = fresh(tmp_path)
    with store.database.transaction():
        stated = claim(Start.PATH, StringValue(value=value), reference_for(store, material))
        [thing] = apply_edits(store, person(), [Create(label=label, claims=[stated])])
    seen = [read_history(store, thing)]
    log = [store.log.log()]
    [statement] = store.statements.statements(thing)
    for edit in (Update(entity=thing, remove=[statement.id]), Update(entity=thing, add=[stated])):
        write_edits(store, person(), [edit])
        seen.append(read_history(store, thing))
        log.append(store.log.log())
    assert all(later[: len(earlier)] == earlier for earlier, later in itertools.pairwise(seen))
    assert all(later[: len(earlier)] == earlier for earlier, later in itertools.pairwise(log))
    assert [len(steps) for steps in seen] == list(range(1, len(seen) + 1))


@pytest.mark.parametrize(
    ("material", "other_material"),
    [pytest.param("file:///a", "file:///b"), pytest.param("file:///a/b%20c.py", "file:///a/b%20d.py")],
)
def test_one_reference_per_agent_and_material(tmp_path: Path, material: str, other_material: str) -> None:
    """
    Arrange: a new store.
    Act: ask for references for the same agent and material twice, and for another material.
    Assert: the same agent and material give one reference id, and the other material gives another.
    """
    store = fresh(tmp_path)
    with store.database.transaction():
        first = store.log.reference(person(), material)
        again = store.log.reference(person(), material)
        other = store.log.reference(person(), other_material)
    assert first == again != other


@pytest.mark.parametrize(
    ("target_path", "holder_label", "material"),
    [("target", "holder", "file:///notes.md"), ("same", "same", "file:///a/b.py")],
)
@pytest.mark.parametrize("prop", [Start.PART_OF, Start.INSTANCE_OF])
def test_removal_not_blocked_and_marked_on_read(
    tmp_path: Path, target_path: str, holder_label: str, material: str, prop: Start
) -> None:
    """
    Arrange: an entity with a statement whose value is a second entity, which has no label and one statement.
    Act: remove the statement of the second entity.
    Assert: the second entity is removed, the statement stays, and a read marks its value as removed.
    """
    store = fresh(tmp_path)
    with store.database.transaction():
        references = reference_for(store, material)
        [target, holder] = apply_edits(
            store,
            person(),
            [
                Create(claims=[claim(Start.PATH, StringValue(value=target_path), references)]),
                Create(label=holder_label),
            ],
        )
        apply_edits(store, person(), [Update(entity=holder, add=[claim(prop, EntityValue(id=target), references)])])
    emptied(store, target)
    [read] = read_entity(store, holder).statements
    assert read.value == Ref(id=target, removed=True)
    assert read_entity(store, target).removed
    assert read_entity(store, target).statements == []


@pytest.mark.parametrize(
    ("prefix", "property_path", "thing_label", "value", "material"),
    [("P", "colour", "thing", "red", "file:///notes.md"), ("Q", "not a property", "box", "large", "file:///b.md")],
)
def test_removed_property_marked_on_read(
    tmp_path: Path, prefix: typing.Literal["P", "Q"], property_path: str, thing_label: str, value: str, material: str
) -> None:
    """
    Arrange: an entity with a statement that uses a property with no label, whose one statement is then removed.
    Act: read the entity.
    Assert: the statement stays, and its property is marked as removed.
    """
    store = fresh(tmp_path)
    with store.database.transaction():
        references = reference_for(store, material)
        [prop, thing] = apply_edits(
            store,
            person(),
            [
                Create(prefix=prefix, claims=[claim(Start.PATH, StringValue(value=property_path), references)]),
                Create(label=thing_label),
            ],
        )
        apply_edits(store, person(), [Update(entity=thing, add=[claim(prop, StringValue(value=value), references)])])
    emptied(store, prop)
    [read] = read_entity(store, thing).statements
    assert read.property == Ref(id=prop, removed=True)


@pytest.mark.parametrize("edit", [Create(), Create(prefix="P"), Create(claims=[])])
def test_empty_entity_refused(tmp_path: Path, edit: Create) -> None:
    """
    Arrange: a new store.
    Act: create an entity with no label and no statements.
    Assert: the write raises EmptyEntity, and nothing is written.
    """
    store = fresh(tmp_path)
    with pytest.raises(EmptyEntity):
        write_edits(store, person(), [edit])
    assert len(store.log.log()) == len(Start)


@pytest.mark.parametrize(
    ("bad", "error"),
    [
        pytest.param(Update(entity="Q999"), UnknownEntity, id="unknown-entity"),
        pytest.param(Update(entity=Start.FILE.value, remove=["S999"]), UnknownStatement, id="unknown-statement"),
    ],
)
@pytest.mark.parametrize("label", ["created first", "path"])
def test_unknown_entity_and_statement_refused_and_nothing_written(
    tmp_path: Path, bad: Update, error: type[Exception], label: str
) -> None:
    """
    Arrange: a write that creates an entity and then names an unknown entity or an unknown statement.
    Act: apply the write.
    Assert: the write raises, and nothing from it is stored, not even the created entity.
    """
    store = fresh(tmp_path)
    before = store.log.entities()
    with pytest.raises(error):
        write_edits(store, person(), [Create(label=label), bad])
    assert len(store.log.log()) == len(Start)
    assert store.log.entities() == before


@pytest.mark.parametrize(
    ("label", "value", "first_material", "second_material", "changes"),
    [
        pytest.param("thing", "x", "file:///a", "file:///b", 3, id="two-files"),
        pytest.param("other", "a/b.py", "file:///a/b.py", "file:///c.md", 3, id="path-value"),
    ],
)
def test_same_claim_from_new_reference_merges(
    tmp_path: Path, label: str, value: str, first_material: str, second_material: str, changes: int
) -> None:
    """
    Arrange: an entity with a statement.
    Act: add the same property and value with the same reference, then with a new reference.
    Assert: the entity keeps one statement with both references, and the repeat makes no change.
    """
    store = fresh(tmp_path)
    with store.database.transaction():
        first = reference_for(store, first_material)
        second = reference_for(store, second_material)
        [thing] = apply_edits(store, person(), [Create(label=label)])
        for references in (first, first, second):
            apply_edits(
                store, person(), [Update(entity=thing, add=[claim(Start.PATH, StringValue(value=value), references)])]
            )
    [statement] = store.statements.statements(thing)
    assert statement.references == first | second
    assert len(read_history(store, thing)) == changes


def snapshot(store: Atlas) -> list[tuple[Entity, list[Step]]]:
    return [(read_entity(store, entity), read_history(store, entity)) for entity in store.log.entities()]


def replayed(
    log: list[Change],
) -> tuple[
    dict[str, dict[str, Statement]], dict[str, str | None], dict[str, list[tuple[int, str | None, list[Statement]]]]
]:
    state: dict[str, dict[str, Statement]] = {}
    labels: dict[str, str | None] = {}
    steps: dict[str, list[tuple[int, str | None, list[Statement]]]] = {}
    for change in log:
        held = state.setdefault(change.entity, {})
        for gone in change.body.removed:
            del held[gone]
        for statement in change.body.added:
            held[statement.id] = statement
        if change.body.set_label:
            labels[change.entity] = change.body.label
        steps.setdefault(change.entity, []).append(
            (change.seq, labels.get(change.entity), sorted(held.values(), key=lambda each: int(each.id[1:])))
        )
    return state, labels, steps


type Operation = Callable[[Atlas, list[str], int, int, str, frozenset[str]], None]


def create(store: Atlas, made: list[str], pick: int, other: int, word: str, references: frozenset[str]) -> None:
    made += apply_edits(
        store,
        person(),
        [
            Create(
                label=word if pick % 2 else None,
                claims=[claim(Start.PATH, StringValue(value=word), references)],
            )
        ],
    )


def add(store: Atlas, made: list[str], pick: int, other: int, word: str, references: frozenset[str]) -> None:
    if made:
        value: Value = EntityValue(id=made[other % len(made)]) if other % 2 else StringValue(value=word)
        prop = Start.PART_OF if other % 2 else Start.PATH
        apply_edits(store, person(), [Update(entity=made[pick % len(made)], add=[claim(prop, value, references)])])


def remove_statement(
    store: Atlas, made: list[str], pick: int, other: int, word: str, references: frozenset[str]
) -> None:
    if made:
        target = made[pick % len(made)]
        held = store.statements.statements(target)
        if held:
            apply_edits(store, person(), [Update(entity=target, remove=[held[other % len(held)].id])])


def remove_statements(
    store: Atlas, made: list[str], pick: int, other: int, word: str, references: frozenset[str]
) -> None:
    if made:
        target = made[pick % len(made)]
        apply_edits(
            store, person(), [Update(entity=target, remove=[each.id for each in store.statements.statements(target)])]
        )


def operations() -> st.SearchStrategy[list[tuple[Operation, int, int, str]]]:
    return st.lists(
        st.tuples(
            st.sampled_from([create, add, remove_statement, remove_statements]),
            st.integers(0, 50),
            st.integers(0, 50),
            st.text(alphabet="abc", min_size=1, max_size=1),
        ),
        max_size=40,
    )


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(operations())
def test_projections_equal_replay_of_log(
    tmp_path_factory: pytest.TempPathFactory, ops: list[tuple[Operation, int, int, str]]
) -> None:
    """
    Arrange: generated sequences of creates, statement adds, and removals of one or all statements of an entity.
    Act: apply them, then rebuild the projections from the change log.
    Assert: the current state and each history step equal a replay of the log, the rebuild equals what was stored,
    ids are unique, well formed and in order, and sequence numbers per entity count up from 1.
    """
    store = generated(tmp_path_factory)
    made: list[str] = []
    for operation, pick, other, word in ops:
        with store.database.transaction():
            operation(store, made, pick, other, word, reference_for(store, word))
    state, labels, steps = replayed(store.log.log())
    for entity in store.log.entities():
        assert {each.id: each for each in store.statements.statements(entity)} == state.get(entity, {})
        assert store.terms.label(entity) == labels.get(entity)
        assert [(step.seq, step.label, step.statements) for step in read_history(store, entity)] == steps.get(
            entity, []
        )
        assert store.entities.removed(entity) == (labels.get(entity) is None and not state.get(entity))
    before = snapshot(store)
    rebuild(store)
    assert snapshot(store) == before
    ids = store.log.entities()
    assert len(ids) == len(set(ids))
    assert all(each[0] in {start.value[0] for start in Start} and each[1:] == str(int(each[1:])) for each in ids)
    assert made == sorted(set(made), key=lambda each: int(each[1:]))
    seqs = [(change.entity, change.seq) for change in store.log.log()]
    assert all(
        [seq for entity, seq in seqs if entity == each] == list(range(1, 1 + sum(1 for e, _ in seqs if e == each)))
        for each in ids
    )


@pytest.mark.parametrize(("first_path", "second_path"), [("a", "b"), ("same", "same")])
def test_ids_never_reused_after_removal(tmp_path: Path, first_path: str, second_path: str) -> None:
    """
    Arrange: an entity that is created with one statement, which is then removed.
    Act: create another entity, with the same or a different statement.
    Assert: the new id is different and higher.
    """
    store = fresh(tmp_path)
    references = reference_for(store, store.database.base)
    [first] = write_edits(
        store, person(), [Create(claims=[claim(Start.PATH, StringValue(value=first_path), references)])]
    )
    emptied(store, first)
    [second] = write_edits(
        store, person(), [Create(claims=[claim(Start.PATH, StringValue(value=second_path), references)])]
    )
    assert int(second[1:]) > int(first[1:])


def node_path(index: int) -> StringValue:
    return StringValue(value=f"n{index}")


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.lists(st.integers(0, 100), min_size=1, max_size=12), st.sets(st.integers(0, 11)))
def test_scope_gives_ancestor_facts_until_a_removed_entity(
    tmp_path_factory: pytest.TempPathFactory, parents: list[int], gone: set[int]
) -> None:
    """
    Arrange: a generated part of tree in which some entities are removed.
    Act: read the scoped facts of each entity.
    Assert: each entity gets the facts of its ancestors up to the first removed one, and each fact is stored once,
    on its own entity.
    """
    store = generated(tmp_path_factory)
    nodes: list[str] = []
    parent_of: dict[int, int] = {}
    with store.database.transaction():
        references = reference_for(store, store.database.base)
        for index, pick in enumerate(parents):
            claims = [claim(Start.PATH, node_path(index), references)]
            if index:
                parent_of[index] = pick % index
                claims.append(claim(Start.PART_OF, EntityValue(id=nodes[pick % index]), references))
            nodes += apply_edits(store, person(), [Create(claims=claims)])
    for index in gone:
        if index < len(nodes):
            emptied(store, nodes[index])
    for index, node in enumerate(nodes):
        expected: list[int] = []
        at: int | None = index
        while at is not None and at not in gone:
            expected.append(at)
            at = parent_of.get(at)
        scoped = read_scopes(store, node)
        assert [each.scope for each in scoped] == [nodes[each] for each in expected]
        assert all(
            [read.value for read in each.statements if read.property.id == Start.PATH]
            == [node_path(nodes.index(each.scope))]
            for each in scoped
        )
    kept = [index for index in range(len(nodes)) if index not in gone]
    assert sorted(store.statements.with_value(Start.PATH, node_path(index)) for index in kept) == sorted(
        [nodes[index]] for index in kept
    )


def scalars() -> st.SearchStrategy[Scalar]:
    return st.one_of(
        st.text(alphabet=st.characters(codec="utf-8", exclude_categories=["Cs", "Cc"])).map(
            lambda text: StringValue(value=text)
        ),
        st.decimals(allow_nan=False, allow_infinity=False).map(lambda number: DecimalValue(value=number)),
        st.datetimes(
            min_value=datetime.fromisoformat("0001-01-02T00:00:00"),
            max_value=datetime.fromisoformat("9999-12-30T00:00:00"),
            timezones=st.integers(-14 * 60, 14 * 60).map(lambda minutes: timezone(timedelta(minutes=minutes))),
        ).map(lambda moment: DateTimeValue(value=moment)),
    )


def direct(base: str, entity: str, prop: Start) -> tuple[URIRef, URIRef]:
    return URIRef(f"{base}{entity}"), URIRef(f"{base}prop/direct/{prop.value}")


def claim_predicate(base: str, prop: Start) -> URIRef:
    return URIRef(f"{base}prop/{prop.value}")


def statement_predicate(base: str, prop: Start) -> URIRef:
    return URIRef(f"{base}prop/statement/{prop.value}")


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(scalars())
def test_scalars_survive_store_read_and_export(tmp_path_factory: pytest.TempPathFactory, value: Scalar) -> None:
    """
    Arrange: a generated string, decimal, or dateTime with an offset.
    Act: store it as a value, read it, and export the store to RDF.
    Assert: the read gives the same type, value and offset, and the export holds a typed literal with that value.
    """
    store = generated(tmp_path_factory)
    with store.database.transaction():
        [thing] = apply_edits(
            store, person(), [Create(claims=[claim(Start.PATH, value, reference_for(store, store.database.base))])]
        )
    [read] = read_entity(store, thing).statements
    assert read.value == value
    assert type(read.value) is type(value)
    match read.value, value:
        case DateTimeValue(value=moment), DateTimeValue(value=wanted):
            assert moment.utcoffset() == wanted.utcoffset()
        case _:
            pass
    graph = store.exporter.exported()
    [literal] = list(graph.objects(*direct(store.database.base, thing, Start.PATH)))
    match literal, value:
        case Literal(), StringValue(value=text):
            assert (literal.datatype, str(literal)) == (rdflib.XSD.string, text)
        case Literal(), DecimalValue(value=number):
            assert literal.datatype == rdflib.XSD.decimal
            assert Decimal(str(literal)) == number
        case Literal(), DateTimeValue(value=moment):
            assert literal.datatype == rdflib.XSD.dateTime
            assert datetime.fromisoformat(str(literal)) == moment
            assert datetime.fromisoformat(str(literal)).utcoffset() == moment.utcoffset()
        case _:
            pytest.fail(f"{literal!r} is not a literal")


@pytest.mark.parametrize(
    ("files", "entry", "reason", "model_name"),
    [
        pytest.param({"d/a.py": "a"}, "d/a.py", Reason.SOURCE, "model", id="nested-source"),
        pytest.param({"notes.md": "n"}, "notes.md", Reason.DOC, "model", id="top-doc"),
    ],
)
def test_export_shape(tmp_path: Path, files: dict[str, str], entry: str, reason: Reason, model_name: str) -> None:
    """
    Arrange: a surveyed directory with one tagged file.
    Act: export the store to RDF.
    Assert: the export has properties with labels, direct claims, statement nodes, and references with their agent
    and material, and no ranks.
    """
    database, repo = repository(tmp_path, files)
    survey(database, repo)
    tag(database, repo, [Tag(entry=entry, reason=reason)])
    store = open_store(database)
    graph = store.exporter.exported()
    base = store.database.base

    def node(name: str) -> URIRef:
        return URIRef(f"{base}{name}")

    for start, label in (
        (Start.PART_OF, store.terms.label(Start.PART_OF)),
        (Start.FILE, store.terms.label(Start.FILE)),
    ):
        assert (node(start.value), RDFS.label, Literal(label)) in graph
    assert (node(Start.PART_OF.value), RDF.type, wikibase().Property) in graph
    [file] = store.statements.with_value(Start.INSTANCE_OF, EntityValue(id=Start.FILE))
    assert (*direct(base, file, Start.INSTANCE_OF), node(Start.FILE.value)) in graph
    [statement] = list(graph.objects(node(file), claim_predicate(base, Start.INVENTORY_REASON)))
    assert (statement, RDF.type, wikibase().Statement) in graph
    assert (
        statement,
        statement_predicate(base, Start.INVENTORY_REASON),
        Literal(reason.value, datatype=rdflib.XSD.string),
    ) in graph
    [reference] = list(graph.objects(statement, PROV.wasDerivedFrom))
    assert (reference, RDF.type, wikibase().Reference) in graph
    assert (reference, PROV.hadPrimarySource, URIRef((repo / entry).resolve().as_uri())) in graph
    [agent] = list(graph.objects(reference, PROV.wasAttributedTo))
    assert (agent, RDF.type, PROV.SoftwareAgent) in graph
    assert (agent, RDFS.label, Literal(model_name)) in graph
    assert not list(graph.subject_objects(wikibase().rank))


@pytest.mark.parametrize("material", ["file:///notes.md", "file:///a/b.py"])
def test_removed_entity_not_exported(tmp_path: Path, material: str) -> None:
    """
    Arrange: an entity that is created with one statement and no label, and whose statement is then removed.
    Act: export the store to RDF.
    Assert: the export has no triples about that entity.
    """
    store = fresh(tmp_path)
    with store.database.transaction():
        [thing] = apply_edits(
            store,
            person(),
            [Create(claims=[claim(Start.PATH, StringValue(value=material), reference_for(store, material))])],
        )
    emptied(store, thing)
    assert not list(store.exporter.exported().predicate_objects(URIRef(f"{store.database.base}{thing}")))


def string(value: Value) -> str:
    match value:
        case StringValue(value=text):
            return text
        case other:
            pytest.fail(f"{other} is not a string")


def entries() -> st.SearchStrategy[str]:
    return st.lists(st.text(alphabet="abcd", min_size=1, max_size=2), min_size=1, max_size=4).map("/".join)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.dictionaries(entries(), st.binary(max_size=64), min_size=1, max_size=12))
def test_listing_into_store(tmp_path_factory: pytest.TempPathFactory, files: dict[str, bytes]) -> None:
    """
    Arrange: a generated tree of files with random bytes.
    Act: survey the tree.
    Assert: each file and each directory on the way has one entity with its relative path and its part of parent,
    each file has its SHA-256, and all statements share one listing reference that names the server and the location.
    """
    database, repo = repository(generated_folder(tmp_path_factory), {})
    written: dict[str, bytes] = {}
    for name, data in sorted(files.items(), key=lambda item: len(item[0])):
        target = repo / name
        if any(parent.is_file() for parent in target.parents) or target.is_dir():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        written[name] = data
    survey(database, repo)
    store = open_store(database)
    [source] = store.statements.with_value(Start.LOCATION, StringValue(value=repo.resolve().as_uri()))

    def values(entity: str, prop: Start) -> list[Value]:
        return [each.value for each in store.statements.statements(entity) if each.property == prop]

    paths = {string(path): entity for entity in list_inside(store, source) for path in values(entity, Start.PATH)}
    top = PurePosixPath()
    folders = {str(parent) for name in written for parent in PurePosixPath(name).parents if parent != top}
    assert set(paths) == set(written) | folders
    for name, entity in paths.items():
        parent = PurePosixPath(name).parent
        assert values(entity, Start.PART_OF) == [EntityValue(id=source if parent == top else paths[str(parent)])]
        match name in written:
            case True:
                assert values(entity, Start.INSTANCE_OF) == [EntityValue(id=Start.FILE)]
                assert values(entity, Start.CONTENT_HASH) == [StringValue(value=sha256(written[name]).hexdigest())]
            case False:
                assert values(entity, Start.INSTANCE_OF) == [EntityValue(id=Start.DIRECTORY)]
                assert values(entity, Start.CONTENT_HASH) == []
    references = {
        ref
        for entity in [source, *paths.values()]
        for each in store.statements.statements(entity)
        for ref in each.references
    }
    assert [(each.id, each.agent, each.material) for each in store.log.references()] == [
        (*references, server_agent(), repo.resolve().as_uri())
    ]


def make(path: Path, count: int) -> list[str]:
    store = open_store(path)
    made = [write_edits(store, person(), [Create(label=f"{os.getpid()}-{index}")])[0] for index in range(count)]
    store.database.close()
    return made


@pytest.mark.parametrize(("processes", "each"), [pytest.param(6, 15, id="many"), pytest.param(2, 60, id="long")])
def test_parallel_writers_lose_nothing(tmp_path: Path, processes: int, each: int) -> None:
    """
    Arrange: several processes that each create entities in one store.
    Act: run them at the same time.
    Assert: every entity is stored with a unique id and its label.
    """
    path = tmp_path / "atlas.sqlite3"
    with ProcessPoolExecutor(max_workers=processes, mp_context=spawned()) as workers:
        made = [entity for batch in workers.map(make, [path] * processes, [each] * processes) for entity in batch]
    store = open_store(path)
    assert len(made) == len(set(made)) == processes * each
    assert all(store.terms.label(entity) is not None for entity in made)


def keep_writing(path: Path, batch: int) -> None:
    store = open_store(path)
    while True:
        write_edits(store, person(), [Create(label=str(index)) for index in range(batch)])


@pytest.mark.parametrize(
    ("batch", "kills", "seconds"), [pytest.param(50, 3, 1.5, id="large-batches"), pytest.param(7, 5, 0.8, id="small")]
)
def test_killed_writer_leaves_store_consistent(tmp_path: Path, batch: int, kills: int, seconds: float) -> None:
    """
    Arrange: a process that writes batches of entities in a loop.
    Act: kill it with SIGKILL, several times, then open the store.
    Assert: every entity reads back with its label and history, a rebuild from the log gives the same reads, and only
    whole batches are stored.
    """
    path = tmp_path / "atlas.sqlite3"
    open_store(path).database.close()
    for _ in range(kills):
        process = spawned().Process(target=keep_writing, args=(path, batch))
        process.start()
        time.sleep(seconds)
        assert process.pid is not None
        os.kill(process.pid, signal.SIGKILL)
        process.join()
    store = open_store(path)
    before = snapshot(store)
    assert all(entity.label is not None and len(steps) == 1 for entity, steps in before)
    rebuild(store)
    assert snapshot(store) == before
    assert len(store.log.log()) == len(store.log.entities())
    assert (len(store.log.entities()) - len(Start)) % batch == 0


@pytest.mark.parametrize(
    ("surveyed", "added", "processes", "paths"),
    [
        pytest.param({}, {"a.py": "a"}, 4, ["", "a.py"], id="first-survey"),
        pytest.param({"a.py": "a"}, {"b/c.md": "c"}, 2, ["", "a.py", "b", "b/c.md"], id="second-survey-of-two"),
        pytest.param({"a/b.py": "b"}, {"a/c.md": "c", "d.md": "d"}, 6, ["", "a", "a/b.py", "a/c.md", "d.md"], id="six"),
    ],
)
def test_parallel_surveys_of_one_location_make_one_entity_per_path(
    tmp_path: Path, surveyed: dict[str, str], added: dict[str, str], processes: int, paths: list[str]
) -> None:
    """
    Arrange: a location, surveyed before in some cases, with new files.
    Act: survey it from several processes at the same time.
    Assert: every survey lists every file, and the store has one source and one entity per path.
    """
    database, repo = repository(tmp_path, surveyed)
    if surveyed:
        survey(database, repo)
    repository(tmp_path, added)

    with ProcessPoolExecutor(max_workers=processes, mp_context=spawned()) as workers:
        outcomes = list(workers.map(survey, [database] * processes, [repo] * processes))

    store = open_store(database)
    assert outcomes == [[Row(entry=entry) for entry in sorted({**surveyed, **added})]] * processes
    assert len(store.statements.with_value(Start.LOCATION, StringValue(value=repo.resolve().as_uri()))) == 1
    assert sorted(
        label
        for entity in store.log.entities()
        if in_scope(entity) and (label := store.terms.label(entity)) is not None
    ) == [str(repo.resolve() / path) for path in paths]


@pytest.mark.parametrize(
    ("files", "command", "syntax", "variable"),
    [
        pytest.param(
            {"a.py": "a"}, ["-m", "data_atlas.export_command"], "turtle", "DATA_ATLAS_DATABASE", id="one-file"
        ),
        pytest.param(
            {"a b/c.md": "c", "d.py": "d"},
            ["-m", "data_atlas.export_command"],
            "turtle",
            "DATA_ATLAS_DATABASE",
            id="space-in-path",
        ),
    ],
)
def test_export_command_writes_turtle(
    tmp_path: Path, files: dict[str, str], command: list[str], syntax: str, variable: str
) -> None:
    """
    Arrange: a surveyed directory, and DATA_ATLAS_DATABASE set to its database.
    Act: run the export command.
    Assert: it writes Turtle that holds the same triples as the export.
    """
    database, repo = repository(tmp_path, files)
    survey(database, repo)
    done = subprocess.run(
        [sys.executable, *command],
        capture_output=True,
        check=True,
        text=True,
        env={**os.environ, variable: str(database)},
    )
    graph = rdflib.Graph().parse(data=done.stdout, format=syntax)
    assert isomorphic(graph, open_store(database).exporter.exported())


def names() -> st.SearchStrategy[str]:
    return st.text(alphabet=st.characters(codec="utf-8", exclude_categories=["Cs"]), min_size=1)


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    st.builds(Agent, kind=st.sampled_from(["Person", "SoftwareAgent"]), name=names()),
    names(),
    st.sampled_from(["turtle", "nt"]),
)
def test_any_agent_name_and_label_survive_export(
    tmp_path_factory: pytest.TempPathFactory, agent: Agent, label: str, syntax: str
) -> None:
    """
    Arrange: a generated agent name and a generated entity label, control characters included.
    Act: export the store to Turtle or N-Triples, and parse it again.
    Assert: the parse gives all triples back, with the agent name and the label unchanged.
    """
    store = generated(tmp_path_factory)
    with store.database.transaction():
        references = frozenset({store.log.reference(agent, store.database.base)})
        [thing] = apply_edits(
            store, agent, [Create(label=label, claims=[claim(Start.PATH, StringValue(value=agent.name), references)])]
        )
    graph = store.exporter.exported()
    reparsed = rdflib.Graph().parse(data=graph.serialize(format=syntax), format=syntax)
    assert len(reparsed) == len(graph)
    [agent_node] = list(reparsed.subjects(RDF.type, PROV[agent.kind]))
    assert list(reparsed.objects(agent_node, RDFS.label)) == [Literal(agent.name)]
    assert list(reparsed.objects(URIRef(f"{store.database.base}{thing}"), RDFS.label)) == [Literal(label)]


@pytest.mark.parametrize(
    ("files", "entry", "reason", "model"),
    [
        pytest.param({"a.py": "a"}, "a.py", Reason.SOURCE, Agent(kind="SoftwareAgent", name="model"), id="top"),
        pytest.param({"x y/z.md": "z"}, "x y/z.md", Reason.DOC, Agent(kind="SoftwareAgent", name="model"), id="nested"),
    ],
)
def test_tag_reference_names_the_model(
    tmp_path: Path, files: dict[str, str], entry: str, reason: Reason, model: Agent
) -> None:
    """
    Arrange: a surveyed directory with one file.
    Act: tag the file.
    Assert: the listing reference names the server and the location, and the tag reference names the model and the
    file.
    """
    database, repo = repository(tmp_path, files)
    survey(database, repo)
    tag(database, repo, [Tag(entry=entry, reason=reason)])
    references = open_store(database).log.references()
    assert [(each.agent, each.material) for each in references] == [
        (server_agent(), repo.resolve().as_uri()),
        (model, (repo / entry).resolve().as_uri()),
    ]


@pytest.mark.parametrize(("variable", "value"), [("DATA_ATLAS_DATABASE", ""), ("DATA_ATLAS_DATABASE", "  ")])
def test_database_setting_unset_refused(monkeypatch: pytest.MonkeyPatch, variable: str, value: str) -> None:
    """
    Arrange: DATA_ATLAS_DATABASE empty or blank.
    Act: read the database setting.
    Assert: it raises BadSettings that names the setting.
    """
    monkeypatch.setenv(variable, value)
    with pytest.raises(BadSettings) as refused:
        load_settings(DatabaseSettings)
    assert [each.name for each in explain_settings(refused.value)] == [variable]


@pytest.mark.parametrize(
    ("variable", "name"), [("DATA_ATLAS_DATABASE", "atlas.sqlite3"), ("DATA_ATLAS_DATABASE", "a b/c.db")]
)
def test_database_setting_names_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variable: str, name: str
) -> None:
    """
    Arrange: DATA_ATLAS_DATABASE set to a file path.
    Act: read the database setting.
    Assert: it gives that path, resolved.
    """
    monkeypatch.setenv(variable, str(tmp_path / name))
    assert load_settings(DatabaseSettings).database == (tmp_path / name).resolve()
