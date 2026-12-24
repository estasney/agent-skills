import re
from urllib.parse import quote

import hypothesis
import pytest
from hypothesis import given
from hypothesis import strategies as st

from agent_skills_mcp.atlas.errors import Refusal
from agent_skills_mcp.atlas.extraction.directives import Position, find_position


def encode_term(term: str) -> str:
    return quote(term, safe="").replace("-", "%2D")


def build_directive(prefix: str, start: str, end: str, suffix: str) -> str:
    terms: list[str] = [
        *([f"{encode_term(prefix)}-"] if prefix else []),
        encode_term(start),
        *([encode_term(end)] if end else []),
        *([f"-{encode_term(suffix)}"] if suffix else []),
    ]
    return "text=" + ",".join(terms)


@st.composite
def draw_span(draw: st.DrawFn) -> tuple[str, tuple[str, str, str, str]]:
    text: str = draw(st.text(st.sampled_from("aab -%\n\u00e9"), min_size=1, max_size=30))
    start: int = draw(st.integers(0, len(text) - 1))
    end: int = draw(st.integers(start + 1, len(text)))
    before: int = draw(st.integers(max(0, start - 2), start))
    after: int = draw(st.integers(end, min(len(text), end + 2)))
    if draw(st.booleans()):
        return text, (text[before:start], text[start:end], "", text[end:after])
    first: int = draw(st.integers(start + 1, min(start + 2, end)))
    last: int = draw(st.integers(max(first, end - 2), end))
    return text, (text[before:start], text[start:first], text[last:end], text[end:after])


@hypothesis.settings(max_examples=300, deadline=None)
@given(case=draw_span())
def test_generated_directives_resolve_as_a_regular_expression_finds_them(
    case: tuple[str, tuple[str, str, str, str]],
) -> None:
    """
    Arrange: generated text over a small alphabet that forces repeats, and a directive for a span in it. The prefix is
    the text just before the span, and the suffix is the text just after it. The start term is the whole span, or the
    start and end terms are its first and last characters. Each optional term is present or empty.
    Act: resolve the directive in the text.
    Assert: a span that begins or ends with white space is refused as such. Any other directive resolves to the one
    match of a regular expression for its terms. It is refused as unmatched when there are none or several.
    """
    text, terms = case
    _, start, end, _ = terms
    before, first, last, after = (re.escape(each) for each in terms)
    through = f"(?:(?:(?!{last}).)*{last})+?" if end else ""
    found = re.finditer(f"(?<={before})(?=({first}{through}){after})", text, re.DOTALL)
    expected = [each.span(1) for each in found]
    edged = start[0].isspace() or (end or start)[-1].isspace()

    try:
        result = find_position(text, build_directive(*terms))
    except Refusal as why:
        assert edged == ("white space" in why.wrong), f"{terms} in {text!r} refused with {why.wrong!r}"
        if edged:
            return
        assert not edged, f"{terms} in {text!r} unmatched with white space at an edge"
        assert len(expected) != 1, f"{terms} in {text!r} unmatched but has {expected}"
        return

    assert not edged, f"{terms} in {text!r} resolved with white space at an edge"
    assert [(result.start, result.stop)] == expected


@pytest.mark.parametrize(
    ("text", "sent", "quote"),
    [
        pytest.param(
            "match suffix2 prefix match suffix3 matchEnd suffix4 matchEnd suffix5",
            "text=prefix%20-,match,matchEnd,-%20suffix5",
            "match suffix3 matchEnd suffix4 matchEnd",
            id="range-end-matches-correct-suffix",
        ),
        pytest.param(
            "match suffix2 prefix match suffix3 matchEnd suffix4 matchEnd suffix5",
            "text=prefix%20-,match,matchEnd,-%20suffix4",
            "match suffix3 matchEnd",
            id="first-end-with-the-suffix",
        ),
        pytest.param(
            "an example of one text fragment and another text fragment",
            "text=an%20example,text%20fragment",
            "an example of one text fragment",
            id="first-end-without-a-suffix",
        ),
        pytest.param(
            "this is an example text fragment, here is an example text",
            "text=this%20is%20-,an%20example,-%20text%20fragment",
            "an example",
            id="prefix-and-suffix",
        ),
        pytest.param("foo foo foo bar bar bar", "text=foo%20foo,-%20bar", "foo foo", id="overlapping-exact-matches"),
        pytest.param("The quick brown fox jumped", "text=quick,bro,-wn", "quick bro", id="suffix-inside-a-word"),
    ],
)
def test_examples_of_the_text_fragments_algorithm(text: str, sent: str, quote: str) -> None:
    """
    Arrange: a text and a directive from the examples of the WICG text fragments specification and its web platform
    tests, with the white space next to a prefix or suffix written out, because matching here is exact.
    Act: resolve the directive.
    Assert: it resolves to the passage the example gives.
    """
    result = find_position(text, sent)

    assert text[result.start : result.stop] == quote


@pytest.mark.parametrize("said", ["It matches no text"])
@pytest.mark.parametrize(
    ("text", "sent"),
    [
        pytest.param("The quick brown fox jumped", "text=quick,jumped,-%20fox", id="suffix-precedes-the-end"),
        pytest.param("The quick brown fox jumped", "text=The%20-,quick,fox,-%20brown", id="suffix-before-the-end"),
        pytest.param("The quick brown fox jumped", "text=brown,quick", id="inverted-range"),
        pytest.param("The quick brown fox jumped", "text=quick,null", id="end-not-in-the-text"),
    ],
)
def test_examples_the_text_fragments_algorithm_does_not_match(text: str, sent: str, said: str) -> None:
    """
    Arrange: a text and a directive that the web platform tests for text fragments expect not to match.
    Act: resolve the directive.
    Assert: it is refused as unmatched.
    """
    with pytest.raises(Refusal, match=said):
        find_position(text, sent)


@pytest.mark.parametrize(
    ("text", "sent", "quote"),
    [
        pytest.param("na S\u00e3o Paulo", "text=S\u00e3o%20Paulo", "S\u00e3o Paulo", id="start"),
        pytest.param("de \u00e3 a \u00e9 fim", "text=\u00e3,\u00e9,-%20fim", "\u00e3 a \u00e9", id="start-and-end"),
        pytest.param("\u00e3b \u00e9b", "text=\u00e9-,b", "b", id="prefix"),
        pytest.param("\u30a6\u30a3\u30ad", "text=\u30a3", "\u30a3", id="katakana"),
        pytest.param("a \U0001f600 b", "text=\U0001f600", "\U0001f600", id="outside-the-basic-plane"),
        pytest.param("S\u00e3o", "text=S%C3%A3o", "S\u00e3o", id="percent-encoded"),
    ],
)
def test_a_non_ascii_character_may_be_sent_as_it_is(text: str, sent: str, quote: str) -> None:
    """
    Arrange: a text with characters outside ASCII and a directive that has them raw or percent-encoded.
    Act: resolve the directive.
    Assert: it resolves to the text it names.
    """
    result = find_position(text, sent)

    assert text[result.start : result.stop] == quote


@pytest.mark.parametrize("each", [" ", '"', "<", ">", "`", "&", "\n", "\x7f", "\x85", "\ud800", "\ufdd0", "\uffff"])
def test_a_character_the_standard_does_not_allow_must_be_percent_encoded(each: str) -> None:
    """
    Arrange: a directive with a raw character that is not a URL code point, or that separates directives.
    Act: resolve the directive.
    Assert: it is refused, and the refusal names the character.
    """
    with pytest.raises(Refusal, match=re.escape(repr(each))):
        find_position(f"a{each}b", f"text=a{each}b")


@pytest.mark.parametrize("said", ["begins or ends with white space"])
@pytest.mark.parametrize(
    ("text", "sent"),
    [
        pytest.param("alpha beta alpha", "text=alpha-,%20beta", id="leading-space-after-prefix"),
        pytest.param("alpha beta alpha", "text=beta%20,-alpha", id="trailing-space-before-suffix"),
        pytest.param("a  b", "text=%20", id="white-space-matching-twice"),
        pytest.param("a \tb", "text=%20,%09", id="white-space-start-and-end"),
    ],
)
def test_a_span_with_white_space_at_an_edge_is_refused(text: str, sent: str, said: str) -> None:
    """
    Arrange: a text and a directive whose span begins or ends with white space.
    Act: resolve the directive.
    Assert: it is refused for the white space, before any count of matches.
    """
    with pytest.raises(Refusal, match=said):
        find_position(text, sent)


@pytest.mark.parametrize(
    ("text", "sent", "expected"),
    [
        pytest.param("alpha beta alpha", "text=%20-,beta", Position(start=6, stop=10), id="space-in-prefix"),
        pytest.param("alpha beta alpha", "text=beta,-%20alpha", Position(start=6, stop=10), id="space-in-suffix"),
        pytest.param("one two three", "text=one,three", Position(start=0, stop=13), id="space-inside-the-span"),
    ],
)
def test_white_space_in_a_prefix_suffix_or_inside_the_span_is_accepted(
    text: str, sent: str, expected: Position
) -> None:
    """
    Arrange: a text and a directive with white space only in its prefix, its suffix or inside its span.
    Act: resolve the directive.
    Assert: it resolves to its one position.
    """
    result = find_position(text, sent)

    assert result == expected
