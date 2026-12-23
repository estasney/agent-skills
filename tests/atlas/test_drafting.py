from pathlib import Path

import pytest
import time_machine

from agent_skills_mcp.atlas.editing import Create, Edits, Terms, Update
from agent_skills_mcp.atlas.entities import Duplicate
from agent_skills_mcp.atlas.ids import UnknownEntity
from agent_skills_mcp.atlas.records import Claim, StringValue
from agent_skills_mcp.atlas.vocabulary import Start

from .reads import list_rows, list_statements, read_label
from .tools import call_store
from .writes import build_person, create_entities, create_store, ensure_reference, write_edits


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(("ledger", "a table"), ("ledger", "a table"), id="same"),
        pytest.param(("ledger", "a table"), ("LEDGER", "A  Table"), id="other-case-and-spaces"),
    ],
)
def test_two_equal_new_entities_in_one_call_are_refused(
    tmp_path: Path, first: tuple[str, str], second: tuple[str, str]
) -> None:
    """
    Arrange: a store without entities of a user.
    Act: create two entities with the same label and description in one call.
    Assert: the call is refused with the id of the first one, and no row is stored.
    """
    store = create_store(tmp_path)
    before = call_store(store, list_rows)

    with pytest.raises(Duplicate) as refused:
        create_entities(store, build_person(), [first, second])

    assert refused.value.entity == "Q3"
    assert call_store(store, list_rows) == before


@pytest.mark.parametrize(("label", "description", "new"), [("ledger", "a table", "journal")])
def test_a_name_that_an_earlier_edit_gave_up_is_free(tmp_path: Path, label: str, description: str, new: str) -> None:
    """
    Arrange: an entity.
    Act: rename it and create another entity with its old label and its description, in one call.
    Assert: both are stored.
    """
    store = create_store(tmp_path)
    [entity] = create_entities(store, build_person(), [(label, description)])

    _, made = write_edits(
        store, build_person(), [Terms(entity=entity, label=new), Create(label=label, description=description)]
    )

    assert (call_store(store, read_label, entity), call_store(store, read_label, made)) == (new, label)


@pytest.mark.parametrize(
    ("held", "taken"), [pytest.param(("ledger", "a table"), ("journal", "a book"), id="label-then-description")]
)
def test_a_name_reached_in_two_edits_is_refused(tmp_path: Path, held: tuple[str, str], taken: tuple[str, str]) -> None:
    """
    Arrange: two entities.
    Act: give the first the label of the second, and then its description, in one call.
    Assert: the call is refused with the id of the second, and no row changed.
    """
    store = create_store(tmp_path)
    entity, other = create_entities(store, build_person(), [held, taken])
    before = call_store(store, list_rows)

    with pytest.raises(Duplicate) as refused:
        write_edits(
            store, build_person(), [Terms(entity=entity, label=taken[0]), Terms(entity=entity, description=taken[1])]
        )

    assert refused.value.entity == other
    assert call_store(store, list_rows) == before


@pytest.mark.parametrize(("label", "description", "new", "paths"), [("ledger", "a table", "journal", ("a", "b"))])
def test_two_edits_of_one_entity_store_the_rows_of_two_calls(
    tmp_path: Path, clock: time_machine.Traveller, label: str, description: str, new: str, paths: tuple[str, str]
) -> None:
    """
    Arrange: two stores with the same entity and the same reference, at a fixed time.
    Act: send four edits of the entity in one call to the first store, and in four calls to the second.
    Assert: every table has the same rows in both.
    """
    together, apart = create_store(tmp_path / "together"), create_store(tmp_path / "apart")
    found: list[dict[str, list[tuple[object, ...]]]] = []
    for store in (together, apart):
        [entity] = create_entities(store, build_person(), [(label, description)])
        reference = call_store(store, ensure_reference, build_person(), "file:///survey")
        first, second = (
            Claim(property=Start.PATH, value=StringValue(value=path), references=frozenset({reference}))
            for path in paths
        )
        write_edits(store, build_person(), [Update(entity=entity, add=[first])])
        [held] = call_store(store, list_statements, entity)
        edits: list[Edits] = [
            Update(entity=entity, add=[second], remove=[held.id]),
            Terms(entity=entity, label=new, add_aliases=[label]),
            Terms(entity=entity, label=label, description=new),
            Update(entity=entity, add=[first]),
        ]
        for sent in [edits] if store is together else [[each] for each in edits]:
            write_edits(store, build_person(), sent)
        found.append(call_store(store, list_rows))

    assert found[0] == found[1]


@pytest.mark.parametrize("unknown", ["Q999"])
def test_a_refused_edit_in_the_middle_stores_nothing(tmp_path: Path, unknown: str) -> None:
    """
    Arrange: a store with one entity.
    Act: send a new entity, an edit of an unknown entity and an edit of the stored entity in one call.
    Assert: the call is refused with the unknown id, and no row changed.
    """
    store = create_store(tmp_path)
    [entity] = create_entities(store, build_person(), [("ledger", "a table")])
    before = call_store(store, list_rows)

    with pytest.raises(UnknownEntity) as refused:
        write_edits(
            store,
            build_person(),
            [
                Create(label="orders", description="a file"),
                Terms(entity=unknown, label="journal"),
                Terms(entity=entity, label="book"),
            ],
        )

    assert refused.value.entity == unknown
    assert call_store(store, list_rows) == before
