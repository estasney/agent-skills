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
        atlas("mark", range="R1", directives=["text=%20name"])

    assert str(refused.value) == (
        'directives[0] is "text=%20name". '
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
        "range: Missing required argument. Accepted: an R id that list_ranges listed",
        'rng is "R1". Unexpected keyword argument',
    ]


def test_a_decision_gets_the_lines_of_the_one_form_with_the_fewest_problems(atlas: Atlas) -> None:
    """
    Arrange: a server.
    Act: resolve with a decision whose `entity` key is misspelled.
    Assert: the lines are the two problems of a match, and no line is about a create.
    """
    with pytest.raises(ToolError) as refused:
        atlas("resolve", range="R1", decisions=[{"item": "M1", "entty": "Q1"}])

    assert str(refused.value).splitlines() == [
        "decisions[0].entity: Field required. Accepted: the Q id of the entity that the item is",
        'decisions[0].entty is "Q1". Extra inputs are not permitted',
    ]


def test_a_change_that_is_close_to_no_one_form_gets_one_line_with_the_keys_of_each_form(atlas: Atlas) -> None:
    """
    Arrange: a server.
    Act: edit an entity with an empty change.
    Assert: one line gives the description of the change and the keys of each of the five forms.
    """
    with pytest.raises(ToolError) as refused:
        atlas("edit_entity", entity="Q1", change={})

    assert str(refused.value) == (
        "change: It matches none of the accepted forms. "
        "Accepted: a new label, a new description, aliases to add, files to link, or files to unlink. "
        "A form has the keys {label} or {description} or {aliases} or {files} or {unlink_files}"
    )


def test_a_line_cuts_a_long_text_and_does_not_show_an_object(atlas: Atlas) -> None:
    """
    Arrange: a server.
    Act: search for a number, then add an alias of 200 letters and an alias that is an object.
    Assert: the number is shown, the text is cut after 80 letters, and the object is not shown.
    """
    with pytest.raises(ToolError) as number:
        atlas("search_entities", search=7)
    with pytest.raises(ToolError) as aliases:
        atlas("edit_entity", entity="Q1", change={"aliases": ["a" * 200, {"name": "b"}], "more": "a" * 200})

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
