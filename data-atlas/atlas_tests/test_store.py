import multiprocessing
import os
import signal
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from pathlib import Path, PurePosixPath

import pytest
import rdflib
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from rdflib import Literal, URIRef
from rdflib.namespace import PROV, RDF, RDFS

from data_atlas.inventory import Reason, Tag, survey, tag
from data_atlas.rdf import WIKIBASE, exported
from data_atlas.store import (
    Agent,
    Change,
    Claim,
    Create,
    DateTimeValue,
    DecimalValue,
    EmptyEntity,
    EntityValue,
    Ref,
    Remove,
    Start,
    Statement,
    Store,
    StringValue,
    UnknownEntity,
    UnknownStatement,
    Update,
    opened,
)


def person() -> Agent:
    return Agent(kind="Person", name="tester")


def fresh(tmp_path: Path) -> Store:
    return Store(tmp_path / "ws" / "store.sqlite3", base="urn:test:")


def said(store: Store, prop: str, value: EntityValue | StringValue | DecimalValue | DateTimeValue) -> Claim:
    return Claim(property=prop, value=value, references=frozenset({store.reference(person(), "file:///notes.md")}))


def test_starting_properties_and_classes(tmp_path: Path) -> None:
    """
    Arrange: a new store.
    Act: read its entities.
    Assert: it holds the seven starting properties and the two starting classes, with their labels, and none is
    removed.
    """
    store = fresh(tmp_path)
    assert [(entity, store.label(entity)) for entity in store.entities()] == [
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
    assert [start.value for start in Start] == store.entities()
    assert not any(store.removed(entity) for entity in store.entities())


def test_reopen_keeps_base_and_creates_nothing(tmp_path: Path) -> None:
    """
    Arrange: a store created with a default base IRI.
    Act: open it again and pass a different base IRI.
    Assert: the base IRI is unchanged, and no new changes are written.
    """
    store = Store(tmp_path / "store.sqlite3")
    base = store.base
    store.close()
    again = Store(tmp_path / "store.sqlite3", base="urn:other:")
    assert again.base == base
    assert len(again.log()) == len(Start)


def test_default_base_differs_per_store(tmp_path: Path) -> None:
    """
    Arrange: two new stores with the default base IRI.
    Act: read each base IRI.
    Assert: they differ, and each has the form urn:data-atlas:<id>:.
    """
    first = Store(tmp_path / "a" / "store.sqlite3").base
    second = Store(tmp_path / "b" / "store.sqlite3").base
    assert first != second
    assert first.startswith("urn:data-atlas:")
    assert first.endswith(":")


def test_change_log_is_append_only(tmp_path: Path) -> None:
    """
    Arrange: a new store.
    Act: update and then delete rows of the change log with SQL.
    Assert: each statement is refused as append-only.
    """
    store = fresh(tmp_path)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        store.connection.execute("UPDATE change SET at = 'x'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        store.connection.execute("DELETE FROM change")


def test_one_reference_per_agent_and_material(tmp_path: Path) -> None:
    """
    Arrange: a new store.
    Act: ask for references for the same agent and material twice, and for another material.
    Assert: the same agent and material give one reference id, and the other material gives another.
    """
    store = fresh(tmp_path)
    with store.transaction():
        first = store.reference(person(), "file:///a")
        again = store.reference(person(), "file:///a")
        other = store.reference(person(), "file:///b")
    assert first == again != other


def test_removal_not_blocked_and_marked_on_read(tmp_path: Path) -> None:
    """
    Arrange: an entity with a part of statement that points at a second entity.
    Act: remove the second entity.
    Assert: the removal succeeds, the statement stays, and a read marks its value as removed.
    """
    store = fresh(tmp_path)
    with store.transaction():
        [target, holder] = store.apply(person(), [Create(label="target"), Create(label="holder")])
        store.apply(person(), [Update(entity=holder, add=[said(store, Start.PART_OF, EntityValue(id=target))])])
    store.write(person(), [Remove(entity=target)])
    held = store.entity(holder)
    assert held.statements[0].value == Ref(id=target, removed=True)
    assert store.entity(target).removed
    assert store.entity(target).statements == []


def test_removed_property_marked_on_read(tmp_path: Path) -> None:
    """
    Arrange: an entity with a statement that uses a property, which is then removed.
    Act: read the entity.
    Assert: the statement stays, and its property is marked as removed.
    """
    store = fresh(tmp_path)
    with store.transaction():
        [prop, thing] = store.apply(person(), [Create(prefix="P", label="colour"), Create(label="thing")])
        store.apply(person(), [Update(entity=thing, add=[said(store, prop, StringValue(value="red"))])])
    store.write(person(), [Remove(entity=prop)])
    assert store.entity(thing).statements[0].property == Ref(id=prop, removed=True)


def test_empty_entity_refused(tmp_path: Path) -> None:
    """
    Arrange: a new store.
    Act: create an entity with no label and no statements.
    Assert: the write raises EmptyEntity.
    """
    with pytest.raises(EmptyEntity):
        fresh(tmp_path).write(person(), [Create()])


def test_unknown_entity_and_statement_refused_and_nothing_written(tmp_path: Path) -> None:
    """
    Arrange: writes that create an entity and also update an unknown entity or remove an unknown statement.
    Act: apply each write.
    Assert: each write raises, and nothing from it is stored, not even the created entity.
    """
    store = fresh(tmp_path)
    before = len(store.log())
    with pytest.raises(UnknownEntity):
        store.write(person(), [Create(label="x"), Update(entity="Q999")])
    with pytest.raises(UnknownStatement):
        store.write(person(), [Create(label="y"), Update(entity="Q1", remove=["S999"])])
    assert len(store.log()) == before
    assert store.entities()[-1] == "Q2"


def test_same_claim_from_new_reference_merges(tmp_path: Path) -> None:
    """
    Arrange: an entity with a statement.
    Act: add the same property and value with the same reference, then with a new reference.
    Assert: the entity keeps one statement with both references, and the repeat makes no change.
    """
    store = fresh(tmp_path)
    with store.transaction():
        first = store.reference(person(), "file:///a")
        second = store.reference(person(), "file:///b")
        [thing] = store.apply(person(), [Create(label="thing")])
        claim = Claim(property=Start.PATH, value=StringValue(value="x"), references=frozenset({first}))
        store.apply(person(), [Update(entity=thing, add=[claim])])
        store.apply(person(), [Update(entity=thing, add=[claim])])
        store.apply(
            person(), [Update(entity=thing, add=[claim.model_copy(update={"references": frozenset({second})})])]
        )
    [statement] = store.statements(thing)
    assert statement.references == {first, second}
    assert len(store.history(thing)) == 3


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


def operations() -> st.SearchStrategy[list[tuple[str, int, int, str]]]:
    return st.lists(
        st.tuples(
            st.sampled_from(["create", "add", "remove-statement", "remove-entity"]),
            st.integers(0, 50),
            st.integers(0, 50),
            st.sampled_from(["a", "b", "c"]),
        ),
        max_size=40,
    )


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(operations())
def test_projections_equal_replay_of_log(
    tmp_path_factory: pytest.TempPathFactory, ops: list[tuple[str, int, int, str]]
) -> None:
    """
    Arrange: generated sequences of creates, statement adds, statement removals and entity removals.
    Act: apply them, then rebuild the projections from the change log.
    Assert: the current state and each history step equal a replay of the log, the rebuild equals what was stored,
    ids are unique and in order, and sequence numbers per entity count up from 1.
    """
    store = Store(tmp_path_factory.mktemp("s") / "store.sqlite3", base="urn:test:")
    made: list[str] = []
    minted: list[str] = []
    for kind, pick, other, word in ops:
        with store.transaction():
            reference = store.reference(person(), f"file:///{word}")
            match kind:
                case "create":
                    [entity] = store.apply(
                        person(),
                        [
                            Create(
                                label=word if pick % 2 else None,
                                claims=[
                                    Claim(
                                        property=Start.PATH,
                                        value=StringValue(value=word),
                                        references=frozenset({reference}),
                                    )
                                ],
                            )
                        ],
                    )
                    made.append(entity)
                    minted.append(entity)
                case "add" if made:
                    target = made[pick % len(made)]
                    value = EntityValue(id=made[other % len(made)]) if other % 2 else StringValue(value=word)
                    store.apply(
                        person(),
                        [
                            Update(
                                entity=target,
                                add=[
                                    Claim(
                                        property=Start.PART_OF if other % 2 else Start.PATH,
                                        value=value,
                                        references=frozenset({reference}),
                                    )
                                ],
                            )
                        ],
                    )
                case "remove-statement" if made:
                    target = made[pick % len(made)]
                    held = store.statements(target)
                    if held:
                        store.apply(person(), [Update(entity=target, remove=[held[other % len(held)].id])])
                case "remove-entity" if made:
                    store.apply(person(), [Remove(entity=made[pick % len(made)])])
                case _:
                    pass
    state, labels, steps = replayed(store.log())
    for entity in store.entities():
        assert {each.id: each for each in store.statements(entity)} == state.get(entity, {})
        assert store.label(entity) == labels.get(entity)
        assert [(step.seq, step.label, step.statements) for step in store.history(entity)] == steps.get(entity, [])
        assert store.removed(entity) == (labels.get(entity) is None and not state.get(entity))
    tables = {
        table: store.dump(table) for table in ("label", "current", "current_reference", "label_history", "history")
    }
    store.rebuild()
    assert {table: store.dump(table) for table in tables} == tables
    ids = store.entities()
    assert len(ids) == len(set(ids))
    assert all(each[0] in "PQ" and each[1:].isdigit() and not each[1:].startswith("0") for each in ids)
    assert minted == sorted(set(minted), key=lambda each: int(each[1:]))
    seqs = [(change.entity, change.seq) for change in store.log()]
    assert all(
        [seq for entity, seq in seqs if entity == each] == list(range(1, 1 + sum(1 for e, _ in seqs if e == each)))
        for each in ids
    )


def test_ids_never_reused_after_removal(tmp_path: Path) -> None:
    """
    Arrange: an entity that is created and removed.
    Act: create another entity.
    Assert: the new id is different and higher.
    """
    store = fresh(tmp_path)
    [first] = store.write(person(), [Create(label="a")])
    store.write(person(), [Remove(entity=first)])
    [second] = store.write(person(), [Create(label="b")])
    assert first != second
    assert int(second[1:]) > int(first[1:])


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
    store = Store(tmp_path_factory.mktemp("s") / "store.sqlite3", base="urn:test:")
    nodes: list[str] = []
    parent_of: dict[int, int] = {}
    with store.transaction():
        reference = store.reference(person(), "file:///tree")
        for index, pick in enumerate(parents):
            claims = [
                Claim(property=Start.PATH, value=StringValue(value=f"n{index}"), references=frozenset({reference}))
            ]
            if index:
                parent_of[index] = pick % index
                claims.append(
                    Claim(
                        property=Start.PART_OF,
                        value=EntityValue(id=nodes[pick % index]),
                        references=frozenset({reference}),
                    )
                )
            [made] = store.apply(person(), [Create(claims=claims)])
            nodes.append(made)
        store.apply(person(), [Remove(entity=nodes[index]) for index in gone if index < len(nodes)])
    for index, node in enumerate(nodes):
        expected: list[int] = []
        at: int | None = index
        while at is not None and at not in gone:
            expected.append(at)
            at = parent_of.get(at)
        scoped = store.scoped(node)
        assert [each.scope for each in scoped] == [nodes[each] for each in expected]
        assert all(
            [read.value for read in each.statements if read.property.id == Start.PATH]
            == [StringValue(value=f"n{nodes.index(each.scope)}")]
            for each in scoped
        )
    paths = [row for row in store.dump("current") if row[2] == Start.PATH.value]
    assert len(paths) == len([index for index in range(len(nodes)) if index not in gone])


def scalars() -> st.SearchStrategy[StringValue | DecimalValue | DateTimeValue]:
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


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(scalars())
def test_scalars_survive_store_read_and_export(
    tmp_path_factory: pytest.TempPathFactory, value: StringValue | DecimalValue | DateTimeValue
) -> None:
    """
    Arrange: a generated string, decimal, or dateTime with an offset.
    Act: store it as a value, read it, and export the store to RDF.
    Assert: the read gives the same type and value, and the export holds a typed literal with that value.
    """
    store = Store(tmp_path_factory.mktemp("s") / "store.sqlite3", base="urn:test:")
    with store.transaction():
        [thing] = store.apply(person(), [Create(label="thing", claims=[said(store, Start.PATH, value)])])
    [read] = store.entity(thing).statements
    assert read.value == value
    assert type(read.value) is type(value)
    match read.value, value:
        case DateTimeValue(value=moment), DateTimeValue(value=wanted):
            assert moment.utcoffset() == wanted.utcoffset()
        case _:
            pass
    graph = exported(store)
    [literal] = list(graph.objects(URIRef(f"urn:test:{thing}"), URIRef("urn:test:prop/direct/P4")))
    assert isinstance(literal, Literal)
    match value:
        case StringValue(value=text):
            assert (literal.datatype, str(literal)) == (rdflib.XSD.string, text)
        case DecimalValue(value=number):
            assert literal.datatype == rdflib.XSD.decimal
            assert Decimal(str(literal)) == number
        case DateTimeValue(value=moment):
            assert literal.datatype == rdflib.XSD.dateTime
            assert datetime.fromisoformat(str(literal)) == moment
            assert datetime.fromisoformat(str(literal)).utcoffset() == moment.utcoffset()
    reparsed = type(graph)().parse(data=graph.serialize(format="nt"), format="nt")
    assert len(reparsed) == len(graph)


def test_export_shape(tmp_path: Path) -> None:
    """
    Arrange: a surveyed directory with one tagged file.
    Act: export the store to RDF.
    Assert: the export has properties with labels, direct claims, statement nodes, and references with their agent
    and material, and no ranks.
    """
    workspace = tmp_path / "ws"
    repo = tmp_path / "repo"
    (repo / "d").mkdir(parents=True)
    (repo / "d" / "a.py").write_text("a")
    survey(workspace, repo)
    tag(workspace, repo, [Tag(entry="d/a.py", reason=Reason.SOURCE)])
    store = opened(workspace)
    graph = exported(store)
    base = store.base

    def node(name: str) -> URIRef:
        return URIRef(f"{base}{name}")

    assert (node("P3"), RDF.type, WIKIBASE.Property) in graph
    assert (node("P3"), RDFS.label, Literal("part of")) in graph
    assert (node("Q1"), RDFS.label, Literal("file")) in graph
    files = store.with_value(Start.INSTANCE_OF, EntityValue(id=Start.FILE))
    [file] = files
    assert (node(file), URIRef(f"{base}prop/direct/P1"), node("Q1")) in graph
    statements = list(graph.objects(node(file), URIRef(f"{base}prop/P7")))
    [statement] = statements
    assert (statement, RDF.type, WIKIBASE.Statement) in graph
    assert (statement, URIRef(f"{base}prop/statement/P7"), Literal("source", datatype=rdflib.XSD.string)) in graph
    [reference] = list(graph.objects(statement, PROV.wasDerivedFrom))
    assert (reference, RDF.type, WIKIBASE.Reference) in graph
    assert (reference, PROV.hadPrimarySource, URIRef((repo / "d" / "a.py").resolve().as_uri())) in graph
    [agent] = list(graph.objects(reference, PROV.wasAttributedTo))
    assert (agent, RDF.type, PROV.SoftwareAgent) in graph
    assert (agent, RDFS.label, Literal("model")) in graph
    assert not list(graph.subject_objects(URIRef("http://wikiba.se/ontology#rank")))


def test_removed_entity_not_exported(tmp_path: Path) -> None:
    """
    Arrange: an entity that is created and removed.
    Act: export the store to RDF.
    Assert: the export has no triples about that entity.
    """
    store = fresh(tmp_path)
    [thing] = store.write(person(), [Create(label="thing")])
    store.write(person(), [Remove(entity=thing)])
    assert not list(exported(store).predicate_objects(URIRef(f"urn:test:{thing}")))


def entries() -> st.SearchStrategy[str]:
    return st.lists(st.sampled_from(["a", "b", "c", "dd"]), min_size=1, max_size=4).map("/".join)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(st.dictionaries(entries(), st.binary(max_size=64), min_size=1, max_size=12))
def test_listing_into_store(tmp_path_factory: pytest.TempPathFactory, files: dict[str, bytes]) -> None:
    """
    Arrange: a generated tree of files with random bytes.
    Act: survey the tree.
    Assert: each file and each directory on the way has one entity with its relative path and its part of parent,
    each file has its SHA-256, and all statements share one listing reference.
    """
    root = tmp_path_factory.mktemp("t")
    repo = root / "repo"
    written: dict[str, bytes] = {}
    for name, data in sorted(files.items(), key=lambda item: len(item[0])):
        target = repo / name
        if any(parent.is_file() for parent in target.parents) or target.is_dir():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        written[name] = data
    survey(root / "ws", repo)
    store = opened(root / "ws")
    [source] = store.with_value(Start.LOCATION, StringValue(value=repo.resolve().as_uri()))

    def values(entity: str, prop: Start) -> list[EntityValue | StringValue | DecimalValue | DateTimeValue]:
        return [each.value for each in store.statements(entity) if each.property == prop]

    paths = {
        path.value: entity
        for entity in store.inside(source)
        for path in values(entity, Start.PATH)
        if isinstance(path, StringValue)
    }
    folders = {str(parent) for name in written for parent in PurePosixPath(name).parents if str(parent) != "."}
    assert set(paths) == set(written) | folders
    for name, entity in paths.items():
        parent = str(PurePosixPath(name).parent)
        assert values(entity, Start.PART_OF) == [EntityValue(id=source if parent == "." else paths[parent])]
        match name in written:
            case True:
                assert values(entity, Start.INSTANCE_OF) == [EntityValue(id=Start.FILE)]
                assert values(entity, Start.CONTENT_HASH) == [StringValue(value=sha256(written[name]).hexdigest())]
            case False:
                assert values(entity, Start.INSTANCE_OF) == [EntityValue(id=Start.DIRECTORY)]
                assert values(entity, Start.CONTENT_HASH) == []
    references = {
        ref for entity in [source, *paths.values()] for each in store.statements(entity) for ref in each.references
    }
    assert len(references) == 1
    assert store.references()[-1].agent.kind == "SoftwareAgent"
    assert store.references()[-1].material == repo.resolve().as_uri()


def make(path: Path, count: int) -> list[str]:
    store = Store(path)
    made = [store.write(person(), [Create(label=f"{os.getpid()}-{index}")])[0] for index in range(count)]
    store.close()
    return made


def test_parallel_writers_lose_nothing(tmp_path: Path) -> None:
    """
    Arrange: six processes that each create 15 entities in one store.
    Act: run them at the same time.
    Assert: all 90 entities are stored with unique ids.
    """
    path = tmp_path / "store.sqlite3"
    with ProcessPoolExecutor(max_workers=6, mp_context=multiprocessing.get_context("spawn")) as workers:
        made = [entity for batch in workers.map(make, [path] * 6, [15] * 6) for entity in batch]
    store = Store(path)
    assert len(made) == len(set(made)) == 90
    assert all(store.label(entity) is not None for entity in made)


def keep_writing(path: Path) -> None:
    store = Store(path)
    while True:
        store.write(person(), [Create(label="x", claims=[]) for _ in range(50)])


def test_killed_writer_leaves_store_consistent(tmp_path: Path) -> None:
    """
    Arrange: a process that writes batches of 50 entities in a loop.
    Act: kill it with SIGKILL, three times.
    Assert: the store passes its integrity check, the projections equal a rebuild, and only whole batches are
    stored.
    """
    path = tmp_path / "store.sqlite3"
    Store(path).close()
    for _ in range(3):
        process = multiprocessing.get_context("spawn").Process(target=keep_writing, args=(path,))
        process.start()
        time.sleep(1.5)
        assert process.pid is not None
        os.kill(process.pid, signal.SIGKILL)
        process.join()
    store = Store(path)
    assert store.connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    tables = {table: store.dump(table) for table in ("label", "label_history")}
    store.rebuild()
    assert {table: store.dump(table) for table in tables} == tables
    assert len(store.log()) == len(store.entities())
    assert (len(store.entities()) - len(Start)) % 50 == 0


def test_parallel_surveys_of_one_location_make_one_source(tmp_path: Path) -> None:
    """
    Arrange: four processes that survey the same location at the same time.
    Act: run them.
    Assert: one survey lists the location, the others are refused, and the store has one source for it.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("a")
    with ProcessPoolExecutor(max_workers=4, mp_context=multiprocessing.get_context("spawn")) as workers:
        outcomes = list(workers.map(survey_or_refused, [tmp_path / "ws"] * 4, [repo] * 4))
    assert sorted(outcomes) == ["listed", "refused", "refused", "refused"]
    store = opened(tmp_path / "ws")
    assert len(store.with_value(Start.LOCATION, StringValue(value=repo.resolve().as_uri()))) == 1


def survey_or_refused(workspace: Path, repo: Path) -> str:
    try:
        survey(workspace, repo)
    except FileExistsError:
        return "refused"
    return "listed"


def test_export_command_writes_turtle(tmp_path: Path) -> None:
    """
    Arrange: a surveyed directory.
    Act: run the export command on the workspace.
    Assert: it writes Turtle that holds the same triples as the export.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("a")
    survey(tmp_path / "ws", repo)
    done = subprocess.run(
        [sys.executable, "-m", "data_atlas.rdf", str(tmp_path / "ws")], capture_output=True, check=True, text=True
    )
    graph = rdflib.Graph().parse(data=done.stdout, format="turtle")
    assert len(graph) == len(exported(opened(tmp_path / "ws")))


def names() -> st.SearchStrategy[str]:
    return st.text(alphabet=st.characters(codec="utf-8", exclude_categories=["Cs"]), min_size=1)


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(names(), names(), st.sampled_from(["Person", "SoftwareAgent"]))
def test_any_agent_name_and_label_survive_export(
    tmp_path_factory: pytest.TempPathFactory, name: str, label: str, agent_kind: str
) -> None:
    """
    Arrange: a generated agent name and a generated entity label, control characters included.
    Act: export the store to Turtle and to N-Triples, and parse each one again.
    Assert: each parse gives all triples back, with the agent name and the label unchanged.
    """
    store = Store(tmp_path_factory.mktemp("s") / "store.sqlite3", base="urn:test:")
    agent = Agent.model_validate({"kind": agent_kind, "name": name})
    with store.transaction():
        reference = store.reference(agent, "file:///notes.md")
        [thing] = store.apply(
            agent,
            [
                Create(
                    label=label,
                    claims=[
                        Claim(property=Start.PATH, value=StringValue(value="x"), references=frozenset({reference}))
                    ],
                )
            ],
        )
    graph = exported(store)
    for syntax in ("turtle", "nt"):
        reparsed = rdflib.Graph().parse(data=graph.serialize(format=syntax), format=syntax)
        assert len(reparsed) == len(graph)
        [agent_node] = list(reparsed.subjects(RDF.type, PROV[agent_kind]))
        assert list(reparsed.objects(agent_node, RDFS.label)) == [Literal(name)]
        assert list(reparsed.objects(URIRef(f"urn:test:{thing}"), RDFS.label)) == [Literal(label)]


def test_tag_reference_names_the_model(tmp_path: Path) -> None:
    """
    Arrange: a surveyed directory with one file.
    Act: tag the file.
    Assert: the listing reference names the server and the location, and the tag reference names the model and the
    file.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("a")
    survey(tmp_path / "ws", repo)
    tag(tmp_path / "ws", repo, [Tag(entry="a.py", reason=Reason.SOURCE)])
    references = opened(tmp_path / "ws").references()
    assert [(each.agent, each.material) for each in references] == [
        (Agent(kind="SoftwareAgent", name="data-atlas"), repo.resolve().as_uri()),
        (Agent(kind="SoftwareAgent", name="model"), (repo / "a.py").resolve().as_uri()),
    ]
