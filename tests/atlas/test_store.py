import itertools
import multiprocessing
import os
import signal
import typing
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from functools import partial
from hashlib import sha256
from multiprocessing.synchronize import Event
from pathlib import Path, PurePosixPath

import pytest
import rdflib
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from rdflib import Literal, URIRef
from rdflib.compare import isomorphic
from rdflib.namespace import PROV, RDF, RDFS
from sqlalchemy import Connection, Engine

from agent_skills_mcp.atlas.counting import Counts
from agent_skills_mcp.atlas.editing import Create, EmptyEntity, UnknownStatement, Update
from agent_skills_mcp.atlas.entities import is_removed
from agent_skills_mcp.atlas.export import build_graph, build_wikibase_namespace
from agent_skills_mcp.atlas.ids import UnknownEntity, ensure_reference, list_entities, list_references
from agent_skills_mcp.atlas.inventory import Reason, Row
from agent_skills_mcp.atlas.mcp import count_ranges, list_inventory, tag_inventory
from agent_skills_mcp.atlas.records import (
    Agent,
    Change,
    Claim,
    DateTimeValue,
    DecimalValue,
    EntityValue,
    Statement,
    StringValue,
    build_server_agent,
)
from agent_skills_mcp.atlas.refusals import explain_settings
from agent_skills_mcp.atlas.setting_store import require_setting
from agent_skills_mcp.atlas.settings import BadRuntimeSettings, DatabaseSettings, get_variable_name, load_settings
from agent_skills_mcp.atlas.statements import find_subjects, list_statements
from agent_skills_mcp.atlas.tagging import Tag
from agent_skills_mcp.atlas.terms import read_label
from agent_skills_mcp.atlas.vocabulary import Start, is_in_scope

from .files import create_location
from .reads import (
    Entity,
    Ref,
    Step,
    list_inside,
    read_entity,
    read_history,
    read_scopes,
    require_string,
    select_changes,
)
from .tools import call_store, open_store, run_export, run_tool, survey_location
from .writes import apply_edits, build_person, create_store, rebuild, write_edits

type Scalar = StringValue | DecimalValue | DateTimeValue
type Value = EntityValue | Scalar


def create_generated_folder(factory: pytest.TempPathFactory) -> Path:
    return factory.mktemp("generated")


def create_generated_store(factory: pytest.TempPathFactory) -> Engine:
    return create_store(create_generated_folder(factory))


def add_reference(connection: Connection, material: str) -> frozenset[str]:
    return frozenset({ensure_reference(connection, build_person(), material)})


def build_claim(prop: str, value: Value, references: frozenset[str]) -> Claim:
    return Claim(property=prop, value=value, references=references)


def remove_all_statements(store: Engine, entity: str) -> None:
    write_edits(
        store,
        build_person(),
        [Update(entity=entity, remove=[each.id for each in call_store(store, list_statements, entity)])],
    )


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
    store = create_store(tmp_path)
    assert [(entity, call_store(store, read_label, entity)) for entity in call_store(store, list_entities)] == expected
    assert [start.value for start in Start] == call_store(store, list_entities)
    assert not any(call_store(store, is_removed, entity) for entity in call_store(store, list_entities))


def test_reopen_keeps_base_and_creates_nothing(tmp_path: Path) -> None:
    """
    Arrange: a store created with the default base IRI.
    Act: open it again.
    Assert: the base IRI is unchanged, and no new changes are written.
    """
    store = open_store(tmp_path / "atlas.sqlite3")
    base = call_store(store, require_setting, "base")
    again = open_store(tmp_path / "atlas.sqlite3")
    assert call_store(again, require_setting, "base") == base
    assert len(call_store(again, select_changes)) == len(Start)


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
    bases = [call_store(open_store(tmp_path / folder / "atlas.sqlite3"), require_setting, "base") for folder in folders]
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
    store = create_store(tmp_path)
    with store.begin() as connection:
        stated = build_claim(Start.PATH, StringValue(value=value), add_reference(connection, material))
        [thing] = apply_edits(connection, build_person(), [Create(label=label, claims=[stated])])
    seen = [call_store(store, read_history, thing)]
    logged = [call_store(store, select_changes)]
    [statement] = call_store(store, list_statements, thing)
    for edit in (Update(entity=thing, remove=[statement.id]), Update(entity=thing, add=[stated])):
        write_edits(store, build_person(), [edit])
        seen.append(call_store(store, read_history, thing))
        logged.append(call_store(store, select_changes))
    assert all(later[: len(earlier)] == earlier for earlier, later in itertools.pairwise(seen))
    assert all(later[: len(earlier)] == earlier for earlier, later in itertools.pairwise(logged))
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
    store = create_store(tmp_path)
    with store.begin() as connection:
        first = ensure_reference(connection, build_person(), material)
        again = ensure_reference(connection, build_person(), material)
        other = ensure_reference(connection, build_person(), other_material)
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
    store = create_store(tmp_path)
    with store.begin() as connection:
        references = add_reference(connection, material)
        [target, holder] = apply_edits(
            connection,
            build_person(),
            [
                Create(claims=[build_claim(Start.PATH, StringValue(value=target_path), references)]),
                Create(label=holder_label),
            ],
        )
        apply_edits(
            connection,
            build_person(),
            [Update(entity=holder, add=[build_claim(prop, EntityValue(id=target), references)])],
        )
    remove_all_statements(store, target)
    [read] = call_store(store, read_entity, holder).statements
    assert read.value == Ref(id=target, removed=True)
    assert call_store(store, read_entity, target).removed
    assert call_store(store, read_entity, target).statements == []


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
    store = create_store(tmp_path)
    with store.begin() as connection:
        references = add_reference(connection, material)
        [prop, thing] = apply_edits(
            connection,
            build_person(),
            [
                Create(prefix=prefix, claims=[build_claim(Start.PATH, StringValue(value=property_path), references)]),
                Create(label=thing_label),
            ],
        )
        apply_edits(
            connection,
            build_person(),
            [Update(entity=thing, add=[build_claim(prop, StringValue(value=value), references)])],
        )
    remove_all_statements(store, prop)
    [read] = call_store(store, read_entity, thing).statements
    assert read.property == Ref(id=prop, removed=True)


@pytest.mark.parametrize("edit", [Create(), Create(prefix="P"), Create(claims=[])])
def test_empty_entity_refused(tmp_path: Path, edit: Create) -> None:
    """
    Arrange: a new store.
    Act: create an entity with no label and no statements.
    Assert: the write raises EmptyEntity, and nothing is written.
    """
    store = create_store(tmp_path)
    with pytest.raises(EmptyEntity):
        write_edits(store, build_person(), [edit])
    assert len(call_store(store, select_changes)) == len(Start)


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
    store = create_store(tmp_path)
    before = call_store(store, list_entities)
    with pytest.raises(error):
        write_edits(store, build_person(), [Create(label=label), bad])
    assert len(call_store(store, select_changes)) == len(Start)
    assert call_store(store, list_entities) == before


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
    store = create_store(tmp_path)
    with store.begin() as connection:
        first = add_reference(connection, first_material)
        second = add_reference(connection, second_material)
        [thing] = apply_edits(connection, build_person(), [Create(label=label)])
        for references in (first, first, second):
            apply_edits(
                connection,
                build_person(),
                [Update(entity=thing, add=[build_claim(Start.PATH, StringValue(value=value), references)])],
            )
    [statement] = call_store(store, list_statements, thing)
    assert statement.references == first | second
    assert len(call_store(store, read_history, thing)) == changes


def read_snapshot(store: Engine) -> list[tuple[Entity, list[Step]]]:
    with store.begin() as connection:
        return [
            (read_entity(connection, entity), read_history(connection, entity)) for entity in list_entities(connection)
        ]


def replay_changes(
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


type Operation = Callable[[Connection, list[str], int, int, str, frozenset[str]], None]


def create_random_entity(
    connection: Connection, made: list[str], pick: int, other: int, word: str, references: frozenset[str]
) -> None:
    made += apply_edits(
        connection,
        build_person(),
        [
            Create(
                label=word if pick % 2 else None,
                claims=[build_claim(Start.PATH, StringValue(value=word), references)],
            )
        ],
    )


def add_random_statement(
    connection: Connection, made: list[str], pick: int, other: int, word: str, references: frozenset[str]
) -> None:
    if made:
        value: Value = EntityValue(id=made[other % len(made)]) if other % 2 else StringValue(value=word)
        prop = Start.PART_OF if other % 2 else Start.PATH
        apply_edits(
            connection,
            build_person(),
            [Update(entity=made[pick % len(made)], add=[build_claim(prop, value, references)])],
        )


def remove_random_statement(
    connection: Connection, made: list[str], pick: int, other: int, word: str, references: frozenset[str]
) -> None:
    if made:
        target = made[pick % len(made)]
        held = list_statements(connection, target)
        if held:
            apply_edits(connection, build_person(), [Update(entity=target, remove=[held[other % len(held)].id])])


def remove_random_statements(
    connection: Connection, made: list[str], pick: int, other: int, word: str, references: frozenset[str]
) -> None:
    if made:
        target = made[pick % len(made)]
        apply_edits(
            connection,
            build_person(),
            [Update(entity=target, remove=[each.id for each in list_statements(connection, target)])],
        )


def draw_operations() -> st.SearchStrategy[list[tuple[Operation, int, int, str]]]:
    return st.lists(
        st.tuples(
            st.sampled_from(
                [create_random_entity, add_random_statement, remove_random_statement, remove_random_statements]
            ),
            st.integers(0, 50),
            st.integers(0, 50),
            st.text(alphabet="abc", min_size=1, max_size=1),
        ),
        max_size=40,
    )


def apply_operations(
    folder: pytest.TempPathFactory, ops: list[tuple[Operation, int, int, str]]
) -> tuple[Engine, list[str]]:
    store = create_generated_store(folder)
    made: list[str] = []
    for operation, pick, other, word in ops:
        with store.begin() as connection:
            operation(connection, made, pick, other, word, add_reference(connection, word))
    return store, made


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(draw_operations())
def test_projections_equal_replay_of_log(
    tmp_path_factory: pytest.TempPathFactory, ops: list[tuple[Operation, int, int, str]]
) -> None:
    """
    Arrange: a new store.
    Act: apply generated sequences of creates, statement adds, and removals of one or all statements of an entity.
    Assert: the current state and each history step equal a replay of the log, ids are unique, well formed and in
    order, and sequence numbers per entity count up from 1.
    """
    store, made = apply_operations(tmp_path_factory, ops)

    state, labels, steps = replay_changes(call_store(store, select_changes))
    for entity in call_store(store, list_entities):
        assert {each.id: each for each in call_store(store, list_statements, entity)} == state.get(entity, {})
        assert call_store(store, read_label, entity) == labels.get(entity)
        assert [
            (step.seq, step.label, step.statements) for step in call_store(store, read_history, entity)
        ] == steps.get(entity, [])
        assert call_store(store, is_removed, entity) == (labels.get(entity) is None and not state.get(entity))
    ids = call_store(store, list_entities)
    assert len(ids) == len(set(ids))
    assert all(each[0] in {start.value[0] for start in Start} and each[1:] == str(int(each[1:])) for each in ids)
    assert made == sorted(set(made), key=lambda each: int(each[1:]))
    seqs = [(change.entity, change.seq) for change in call_store(store, select_changes)]
    assert all(
        [seq for entity, seq in seqs if entity == each] == list(range(1, 1 + sum(1 for e, _ in seqs if e == each)))
        for each in ids
    )


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(draw_operations())
def test_a_rebuild_equals_what_was_stored(
    tmp_path_factory: pytest.TempPathFactory, ops: list[tuple[Operation, int, int, str]]
) -> None:
    """
    Arrange: a store after generated sequences of creates, statement adds and removals.
    Act: rebuild the projections from the change log.
    Assert: every entity reads as before.
    """
    store, _ = apply_operations(tmp_path_factory, ops)
    before = read_snapshot(store)

    rebuild(store)

    assert read_snapshot(store) == before


@pytest.mark.parametrize(("first_path", "second_path"), [("a", "b"), ("same", "same")])
def test_ids_never_reused_after_removal(tmp_path: Path, first_path: str, second_path: str) -> None:
    """
    Arrange: an entity that is created with one statement, which is then removed.
    Act: create another entity, with the same or a different statement.
    Assert: the new id is different and higher.
    """
    store = create_store(tmp_path)
    references = call_store(store, add_reference, call_store(store, require_setting, "base"))
    [first] = write_edits(
        store, build_person(), [Create(claims=[build_claim(Start.PATH, StringValue(value=first_path), references)])]
    )
    remove_all_statements(store, first)
    [second] = write_edits(
        store, build_person(), [Create(claims=[build_claim(Start.PATH, StringValue(value=second_path), references)])]
    )
    assert int(second[1:]) > int(first[1:])


def build_node_path(index: int) -> StringValue:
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
    store = create_generated_store(tmp_path_factory)
    nodes: list[str] = []
    parent_of: dict[int, int] = {}
    with store.begin() as connection:
        references = add_reference(connection, require_setting(connection, "base"))
        for index, pick in enumerate(parents):
            claims = [build_claim(Start.PATH, build_node_path(index), references)]
            if index:
                parent_of[index] = pick % index
                claims.append(build_claim(Start.PART_OF, EntityValue(id=nodes[pick % index]), references))
            nodes += apply_edits(connection, build_person(), [Create(claims=claims)])
    for index in gone:
        if index < len(nodes):
            remove_all_statements(store, nodes[index])
    for index, node in enumerate(nodes):
        expected: list[int] = []
        at: int | None = index
        while at is not None and at not in gone:
            expected.append(at)
            at = parent_of.get(at)
        scoped = call_store(store, read_scopes, node)
        assert [each.scope for each in scoped] == [nodes[each] for each in expected]
        assert all(
            [read.value for read in each.statements if read.property.id == Start.PATH]
            == [build_node_path(nodes.index(each.scope))]
            for each in scoped
        )
    kept = [index for index in range(len(nodes)) if index not in gone]
    assert sorted(call_store(store, find_subjects, Start.PATH, build_node_path(index)) for index in kept) == sorted(
        [nodes[index]] for index in kept
    )


def draw_scalars() -> st.SearchStrategy[Scalar]:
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


def build_direct_pair(base: str, entity: str, prop: Start) -> tuple[URIRef, URIRef]:
    return URIRef(f"{base}{entity}"), URIRef(f"{base}prop/direct/{prop.value}")


def build_claim_predicate(base: str, prop: Start) -> URIRef:
    return URIRef(f"{base}prop/{prop.value}")


def build_statement_predicate(base: str, prop: Start) -> URIRef:
    return URIRef(f"{base}prop/statement/{prop.value}")


def create_scalar(folder: pytest.TempPathFactory, value: Scalar) -> tuple[Engine, str]:
    store = create_generated_store(folder)
    with store.begin() as connection:
        reference = add_reference(connection, require_setting(connection, "base"))
        [thing] = apply_edits(connection, build_person(), [Create(claims=[build_claim(Start.PATH, value, reference)])])
    return store, thing


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(draw_scalars())
def test_scalars_survive_store_and_read(tmp_path_factory: pytest.TempPathFactory, value: Scalar) -> None:
    """
    Arrange: a generated string, decimal, or dateTime with an offset, stored as a value.
    Act: read it.
    Assert: the read gives the same type, value and offset.
    """
    store, thing = create_scalar(tmp_path_factory, value)

    [read] = call_store(store, read_entity, thing).statements

    assert read.value == value
    assert type(read.value) is type(value)
    match read.value, value:
        case DateTimeValue(value=moment), DateTimeValue(value=wanted):
            assert moment.utcoffset() == wanted.utcoffset()
        case _:
            pass


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(draw_scalars())
def test_scalars_survive_export(tmp_path_factory: pytest.TempPathFactory, value: Scalar) -> None:
    """
    Arrange: a generated string, decimal, or dateTime with an offset, stored as a value.
    Act: export the store to RDF.
    Assert: the export holds a typed literal with that value.
    """
    store, thing = create_scalar(tmp_path_factory, value)

    graph = call_store(store, build_graph)

    [literal] = list(graph.objects(*build_direct_pair(call_store(store, require_setting, "base"), thing, Start.PATH)))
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
    database, repo = create_location(tmp_path, files)
    survey_location(database, str(repo))
    run_tool(database, tag_inventory, str(repo), [Tag(entry=entry, reason=reason)])
    store = open_store(database)
    graph = call_store(store, build_graph)
    base = call_store(store, require_setting, "base")

    def build_node(name: str) -> URIRef:
        return URIRef(f"{base}{name}")

    for start, label in (
        (Start.PART_OF, call_store(store, read_label, Start.PART_OF)),
        (Start.FILE, call_store(store, read_label, Start.FILE)),
    ):
        assert (build_node(start.value), RDFS.label, Literal(label)) in graph
    assert (build_node(Start.PART_OF.value), RDF.type, build_wikibase_namespace().Property) in graph
    [file] = call_store(store, find_subjects, Start.INSTANCE_OF, EntityValue(id=Start.FILE))
    assert (*build_direct_pair(base, file, Start.INSTANCE_OF), build_node(Start.FILE.value)) in graph
    [statement] = list(graph.objects(build_node(file), build_claim_predicate(base, Start.INVENTORY_REASON)))
    assert (statement, RDF.type, build_wikibase_namespace().Statement) in graph
    assert (
        statement,
        build_statement_predicate(base, Start.INVENTORY_REASON),
        Literal(reason.value, datatype=rdflib.XSD.string),
    ) in graph
    [reference] = list(graph.objects(statement, PROV.wasDerivedFrom))
    assert (reference, RDF.type, build_wikibase_namespace().Reference) in graph
    assert (reference, PROV.hadPrimarySource, URIRef((repo / entry).resolve().as_uri())) in graph
    [agent] = list(graph.objects(reference, PROV.wasAttributedTo))
    assert (agent, RDF.type, PROV.SoftwareAgent) in graph
    assert (agent, RDFS.label, Literal(model_name)) in graph
    assert not list(graph.subject_objects(build_wikibase_namespace().rank))


@pytest.mark.parametrize("material", ["file:///notes.md", "file:///a/b.py"])
def test_removed_entity_not_exported(tmp_path: Path, material: str) -> None:
    """
    Arrange: an entity that is created with one statement and no label, and whose statement is then removed.
    Act: export the store to RDF.
    Assert: the export had triples about that entity before the removal, and has none after it.
    """
    store = create_store(tmp_path)
    with store.begin() as connection:
        [thing] = apply_edits(
            connection,
            build_person(),
            [
                Create(
                    claims=[build_claim(Start.PATH, StringValue(value=material), add_reference(connection, material))]
                )
            ],
        )
    node = URIRef(f"{call_store(store, require_setting, 'base')}{thing}")
    before = list(call_store(store, build_graph).predicate_objects(node))
    remove_all_statements(store, thing)

    after = list(call_store(store, build_graph).predicate_objects(node))

    assert before
    assert after == []


def draw_entries() -> st.SearchStrategy[str]:
    return st.lists(st.text(alphabet="abcd", min_size=1, max_size=2), min_size=1, max_size=4).map("/".join)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.dictionaries(draw_entries(), st.binary(max_size=64), min_size=1, max_size=12))
def test_listing_into_store(tmp_path_factory: pytest.TempPathFactory, files: dict[str, bytes]) -> None:
    """
    Arrange: a generated tree of files with random bytes.
    Act: survey the tree.
    Assert: each file and each directory on the way has one entity with its relative path and its part of parent,
    each file has its SHA-256, and all statements share one listing reference that names the server and the location.
    """
    database, repo = create_location(create_generated_folder(tmp_path_factory), {})
    written: dict[str, bytes] = {}
    for name, data in sorted(files.items(), key=lambda item: len(item[0])):
        target = repo / name
        if any(parent.is_file() for parent in target.parents) or target.is_dir():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        written[name] = data
    survey_location(database, str(repo))
    store = open_store(database)
    [source] = call_store(store, find_subjects, Start.LOCATION, StringValue(value=repo.resolve().as_uri()))

    def list_values(entity: str, prop: Start) -> list[Value]:
        return [each.value for each in call_store(store, list_statements, entity) if each.property == prop]

    paths = {
        require_string(path): entity
        for entity in call_store(store, list_inside, source)
        for path in list_values(entity, Start.PATH)
    }
    top = PurePosixPath()
    folders = {str(parent) for name in written for parent in PurePosixPath(name).parents if parent != top}
    assert set(paths) == set(written) | folders
    for name, entity in paths.items():
        parent = PurePosixPath(name).parent
        assert list_values(entity, Start.PART_OF) == [EntityValue(id=source if parent == top else paths[str(parent)])]
        match name in written:
            case True:
                assert list_values(entity, Start.INSTANCE_OF) == [EntityValue(id=Start.FILE)]
                assert list_values(entity, Start.CONTENT_HASH) == [StringValue(value=sha256(written[name]).hexdigest())]
            case False:
                assert list_values(entity, Start.INSTANCE_OF) == [EntityValue(id=Start.DIRECTORY)]
                assert list_values(entity, Start.CONTENT_HASH) == []
    references = {
        ref
        for entity in [source, *paths.values()]
        for each in call_store(store, list_statements, entity)
        for ref in each.references
    }
    assert [(each.id, each.agent, each.material) for each in call_store(store, list_references)] == [
        (*references, build_server_agent(), repo.resolve().as_uri())
    ]


def create_labelled_entities(path: Path, count: int) -> list[str]:
    store = open_store(path)
    made = [write_edits(store, build_person(), [Create(label=f"{os.getpid()}-{index}")])[0] for index in range(count)]
    return made


@pytest.mark.parametrize(("processes", "each"), [pytest.param(6, 15, id="many"), pytest.param(2, 60, id="long")])
def test_parallel_writers_lose_nothing(tmp_path: Path, processes: int, each: int) -> None:
    """
    Arrange: several processes that each create entities in one store.
    Act: run them at the same time.
    Assert: every entity is stored with a unique id and its label.
    """
    path = tmp_path / "atlas.sqlite3"
    with ProcessPoolExecutor(max_workers=processes, mp_context=multiprocessing.get_context("spawn")) as workers:
        made = [
            entity
            for batch in workers.map(create_labelled_entities, [path] * processes, [each] * processes)
            for entity in batch
        ]
    store = open_store(path)
    assert len(made) == len(set(made)) == processes * each
    assert all(call_store(store, read_label, entity) is not None for entity in made)


def write_until_killed(path: Path, batch: int, writing: Event) -> None:
    store = open_store(path)
    edits = [Create(label=str(index)) for index in range(batch)]
    write_edits(store, build_person(), edits)
    with store.begin() as connection:
        apply_edits(connection, build_person(), edits[1:])
        writing.set()
        signal.pause()


def parametrize_kills() -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        ("batch", "kills", "limit"),
        [pytest.param(50, 3, 60, id="large-batches"), pytest.param(7, 5, 60, id="small")],
    )


def kill_writers(path: Path, batch: int, kills: int, limit: float) -> None:
    open_store(path)
    context = multiprocessing.get_context("spawn")
    for _ in range(kills):
        writing = context.Event()
        process = context.Process(target=write_until_killed, args=(path, batch, writing))
        process.start()
        started = writing.wait(limit)
        process.kill()
        process.join()
        assert started


@parametrize_kills()
def test_killed_writer_leaves_whole_batches(tmp_path: Path, batch: int, kills: int, limit: float) -> None:
    """
    Arrange: a process that stores a batch of entities and then is in the middle of the next one.
    Act: kill it with SIGKILL, several times, then open the store.
    Assert: the store has one whole batch for each kill. Every entity reads back with its label and history.
    """
    path = tmp_path / "atlas.sqlite3"

    kill_writers(path, batch, kills, limit)
    store = open_store(path)

    assert all(entity.label is not None and len(steps) == 1 for entity, steps in read_snapshot(store))
    assert len(call_store(store, select_changes)) == len(call_store(store, list_entities))
    assert len(call_store(store, list_entities)) == len(Start) + kills * batch


@parametrize_kills()
def test_a_rebuild_after_a_killed_writer_gives_the_same_reads(
    tmp_path: Path, batch: int, kills: int, limit: float
) -> None:
    """
    Arrange: a store whose writer was killed with SIGKILL several times, each time in the middle of a batch.
    Act: rebuild the projections from the change log.
    Assert: the store has one whole batch for each kill, and every entity reads as before.
    """
    path = tmp_path / "atlas.sqlite3"
    kill_writers(path, batch, kills, limit)
    store = open_store(path)
    before = read_snapshot(store)

    rebuild(store)

    assert len(before) == len(Start) + kills * batch
    assert read_snapshot(store) == before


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
    database, repo = create_location(tmp_path, surveyed)
    open_store(database)
    if surveyed:
        run_tool(database, list_inventory, str(repo))
    create_location(tmp_path, added)

    with ProcessPoolExecutor(max_workers=processes, mp_context=multiprocessing.get_context("spawn")) as workers:
        outcomes = list(workers.map(partial(run_tool, database, list_inventory), [str(repo)] * processes))

    store = open_store(database)
    assert [each.result for each in outcomes] == [
        [Row(entry=entry) for entry in sorted({**surveyed, **added})]
    ] * processes
    assert len(call_store(store, find_subjects, Start.LOCATION, StringValue(value=repo.resolve().as_uri()))) == 1
    assert sorted(
        label
        for entity in call_store(store, list_entities)
        if is_in_scope(entity) and (label := call_store(store, read_label, entity)) is not None
    ) == [str(repo.resolve() / path) for path in paths]


@pytest.mark.parametrize("files", [{"a.py": "a"}, {"a b/c.md": "c", "d.py": "d"}], ids=["one-file", "space-in-path"])
@pytest.mark.parametrize(("syntax", "variable"), [("turtle", "DATA_ATLAS_DATABASE")])
def test_export_command_writes_turtle(tmp_path: Path, files: dict[str, str], syntax: str, variable: str) -> None:
    """
    Arrange: a surveyed directory, and DATA_ATLAS_DATABASE set to its database.
    Act: run the export command.
    Assert: it writes Turtle that holds the same triples as the export.
    """
    database, repo = create_location(tmp_path, files)
    survey_location(database, str(repo))

    done = run_export({variable: str(database)})

    graph = rdflib.Graph().parse(data=done.stdout, format=syntax)
    assert isomorphic(graph, call_store(open_store(database), build_graph))


def draw_names() -> st.SearchStrategy[str]:
    return st.text(alphabet=st.characters(codec="utf-8", exclude_categories=["Cs"]), min_size=1)


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(
    st.builds(Agent, kind=st.sampled_from(["Person", "SoftwareAgent"]), name=draw_names()),
    draw_names(),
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
    store = create_generated_store(tmp_path_factory)
    with store.begin() as connection:
        references = frozenset({ensure_reference(connection, agent, require_setting(connection, "base"))})
        [thing] = apply_edits(
            connection,
            agent,
            [Create(label=label, claims=[build_claim(Start.PATH, StringValue(value=agent.name), references)])],
        )
    graph = call_store(store, build_graph)
    reparsed = rdflib.Graph().parse(data=graph.serialize(format=syntax), format=syntax)
    assert len(reparsed) == len(graph)
    [agent_node] = list(reparsed.subjects(RDF.type, PROV[agent.kind]))
    assert list(reparsed.objects(agent_node, RDFS.label)) == [Literal(agent.name)]
    assert list(reparsed.objects(URIRef(f"{call_store(store, require_setting, 'base')}{thing}"), RDFS.label)) == [
        Literal(label)
    ]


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
    database, repo = create_location(tmp_path, files)
    survey_location(database, str(repo))
    run_tool(database, tag_inventory, str(repo), [Tag(entry=entry, reason=reason)])
    references = call_store(open_store(database), list_references)
    assert [(each.agent, each.material) for each in references] == [
        (build_server_agent(), repo.resolve().as_uri()),
        (model, (repo / entry).resolve().as_uri()),
    ]


@pytest.mark.parametrize(("variable", "value"), [("DATA_ATLAS_DATABASE", ""), ("DATA_ATLAS_DATABASE", "  ")])
def test_database_setting_unset_refused(monkeypatch: pytest.MonkeyPatch, variable: str, value: str) -> None:
    """
    Arrange: DATA_ATLAS_DATABASE empty or blank.
    Act: read the database setting.
    Assert: it raises BadRuntimeSettings that names the setting.
    """
    monkeypatch.setenv(variable, value)
    with pytest.raises(BadRuntimeSettings) as refused:
        load_settings(DatabaseSettings)
    assert [each.name for each in explain_settings(refused.value, get_variable_name)] == [variable]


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


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_new_database_counts_no_ranges(tmp_path: Path, name: str) -> None:
    """
    Arrange: a database that holds only its start terms.
    Act: count its ranges.
    Assert: every count is zero.
    """
    open_store(tmp_path / name)

    result = run_tool(tmp_path / name, count_ranges)

    assert result == Counts(**dict.fromkeys(Counts.model_fields, 0))


@pytest.mark.parametrize("name", ["atlas.sqlite3"])
def test_new_database_can_be_exported(tmp_path: Path, name: str) -> None:
    """
    Arrange: a database that holds only its start terms.
    Act: export it.
    Assert: the export has triples.
    """
    store = open_store(tmp_path / name)

    graph = call_store(store, build_graph)

    assert len(graph) > 0
