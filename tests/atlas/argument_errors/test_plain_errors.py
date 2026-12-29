import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def test_a_text_of_another_form_in_a_list_gets_the_description_and_not_the_pattern(atlas: Atlas) -> None:
    """
    Arrange: a server.
    Act: get three entities, where the second id and the third id are not in the form of an entity id.
    Assert: the error has one line for each of the two, with its place, the sent text and the description of an id.
    """
    with pytest.raises(ToolError) as refused:
        atlas("get_entities", entities=["Q1", "R3", "seven"])

    assert str(refused.value).splitlines() == [
        'entities[1] is "R3". It does not have the accepted form. '
        "Accepted: the letter Q and a positive whole number, such as Q12",
        'entities[2] is "seven". It does not have the accepted form. '
        "Accepted: the letter Q and a positive whole number, such as Q12",
    ]


def test_the_sentence_of_a_validator_is_the_whole_explanation(atlas: Atlas) -> None:
    """
    Arrange: a server.
    Act: mark with a directive whose marked text begins with white space.
    Assert: the line has the place, the sent text and the sentence that the validator raised.
    """
    with pytest.raises(ToolError) as refused:
        atlas("mark_range", marks={"range": "R1", "directives": ["text=%20name"], "complete": True})

    assert str(refused.value) == (
        'marks.directives[0] is "text=%20name". '
        "The marked text begins or ends with white space. Put that space in the prefix or the suffix"
    )


def test_a_missing_argument_and_an_unknown_argument_get_one_line_each(atlas: Atlas) -> None:
    """
    Arrange: a server.
    Act: read a range with the id under a wrong name.
    Assert: one line says that `range` is missing and what it accepts, and one line refuses the wrong name.
    """
    with pytest.raises(ToolError) as refused:
        atlas("read_range", rng="R1")

    assert str(refused.value).splitlines() == [
        "range: Missing required keyword only argument. Accepted: an R id that list_pending_ranges listed",
        'rng is "R1". Unexpected keyword argument',
    ]


def test_a_field_of_an_object_in_a_list_gets_its_place_and_its_description(atlas: Atlas) -> None:
    """
    Arrange: a server.
    Act: resolve with a resolution whose `entity` key is misspelled, and one to an id of another form.
    Assert: each line has the place of the field in its resolution. A field with a description gets it.
    """
    sent = [{"mention": "M1", "entty": "Q1"}, {"mention": "M1", "entity": "X1"}]

    with pytest.raises(ToolError) as refused:
        atlas("resolve_mentions", range="R1", resolutions=sent)

    assert str(refused.value).splitlines() == [
        "resolutions[0].entity: Field required. Accepted: the Q id of the entity that the mention means",
        'resolutions[0].entty is "Q1". Extra inputs are not permitted',
        'resolutions[1].entity is "X1". It does not have the accepted form. '
        "Accepted: the Q id of the entity that the mention means",
    ]


def test_a_tagged_union_gets_the_lines_of_its_kind_and_the_place_does_not_show_the_kind(atlas: Atlas) -> None:
    """
    Arrange: a server.
    Act: edit an entity with a relabel that has no label.
    Assert: the line is the error of the sent kind, with the description of that kind and a place without the kind.
    """
    with pytest.raises(ToolError) as change:
        atlas("edit_entity", entity="Q1", change={"kind": "relabel"})

    assert str(change.value) == "change.label: Field required. Accepted: the new label"


def test_a_missing_kind_and_an_unknown_kind_get_one_line_with_the_accepted_kinds(atlas: Atlas) -> None:
    """
    Arrange: a server.
    Act: edit an entity with an empty change, then with a change whose `kind` is `merge`.
    Assert: each change gets one line that names the kinds of the schema. A sent text is shown.
    """
    accepted = '"add_aliases" or "describe" or "link_files" or "relabel" or "unlink_files"'

    with pytest.raises(ToolError) as missing:
        atlas("edit_entity", entity="Q1", change={})
    with pytest.raises(ToolError) as unknown:
        atlas("edit_entity", entity="Q1", change={"kind": "merge"})

    assert str(missing.value) == f"change.kind is missing. It must be {accepted}"
    assert str(unknown.value) == f'change.kind is "merge". It must be {accepted}'


def test_a_line_cuts_a_long_text_and_does_not_show_an_object(atlas: Atlas) -> None:
    """
    Arrange: a server.
    Act: search for a number, then add an alias of 200 letters and an alias that is an object.
    Assert: the number is shown, the text is cut after 80 letters, and the object is not shown.
    """
    change = {"kind": "add_aliases", "aliases": ["a" * 200, {"name": "b"}], "more": "a" * 200}

    with pytest.raises(ToolError) as number:
        atlas("search_entities", search=7)
    with pytest.raises(ToolError) as aliases:
        atlas("edit_entity", entity="Q1", change=change)

    assert str(number.value) == "search is 7. Input should be a valid string. Accepted: the name to look for"
    assert str(aliases.value).splitlines() == [
        "change.aliases[1]: Input should be a valid string",
        f'change.more is "{"a" * 80}…". Extra inputs are not permitted',
    ]


def test_an_error_that_the_code_raised_passes_as_it_is(atlas: Atlas) -> None:
    """
    Arrange: a database with no entity.
    Act: get an entity by an id in the right form.
    Assert: the error is the sentence that the code raised, with nothing added.
    """
    with pytest.raises(ToolError) as refused:
        atlas("get_entities", entities=["Q99"])

    assert str(refused.value) == "Q99 is not an entity"
