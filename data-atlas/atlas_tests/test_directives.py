from urllib.parse import quote

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from data_atlas.directives import Blank, Position, Unmatched, position


def encoded(term: str) -> str:
    return quote(term, safe="").replace("-", "%2D")


def directive(prefix: str, start: str, end: str, suffix: str) -> str:
    terms: list[str] = [
        *([f"{encoded(prefix)}-"] if prefix else []),
        encoded(start),
        *([encoded(end)] if end else []),
        *([f"-{encoded(suffix)}"] if suffix else []),
    ]
    return "text=" + ",".join(terms)


@st.composite
def spans(draw: st.DrawFn) -> tuple[str, tuple[str, str, str, str]]:
    text: str = draw(st.text(st.sampled_from("ab -,&%\n\u00e9\u2603"), min_size=1, max_size=30))
    start: int = draw(st.integers(0, len(text) - 1))
    end: int = draw(st.integers(start + 1, len(text)))
    before: int = draw(st.integers(0, start))
    after: int = draw(st.integers(end, len(text)))
    cut: int = draw(st.integers(start + 1, end))
    return text, (text[before:start], text[start:cut], text[cut:end], text[end:after])


def by_rule_m(text: str, prefix: str, start: str, end: str, suffix: str) -> list[tuple[int, int]]:
    found: list[tuple[int, int]] = []
    for at in range(len(text)):
        if not text.startswith(start, at) or not text[:at].endswith(prefix):
            continue
        stop: int = at + len(start)
        if end:
            later: int = text.find(end, stop)
            if later < 0:
                continue
            stop = later + len(end)
        if text.startswith(suffix, stop):
            found.append((at, stop))
    return found


@settings(max_examples=300, deadline=None)
@given(case=spans())
def test_generated_directives_resolve_by_rule_m(case: tuple[str, tuple[str, str, str, str]]) -> None:
    """
    Arrange: generated text over a small alphabet that forces repeats, and a directive for a span in it, with the
    text just before as prefix, the text just after as suffix, and the span split into start and end terms, each
    optional term present or empty.
    Act: resolve the directive in the text.
    Assert: a span that begins or ends with white space is refused as such; otherwise the directive resolves to
    its one position by rule M, or is refused as unmatched when rule M gives none or several.
    """
    text, terms = case
    _, start, end, _ = terms
    expected = by_rule_m(text, *terms)
    edged = start[0].isspace() or (end or start)[-1].isspace()

    try:
        result = position(text, directive(*terms))
    except Blank:
        assert edged, f"{terms} in {text!r} refused as white space"
        return
    except Unmatched:
        assert not edged and len(expected) != 1, f"{terms} in {text!r} unmatched but has {expected}"
        return

    assert not edged, f"{terms} in {text!r} resolved with white space at an edge"
    assert [(result.start, result.end)] == expected


@pytest.mark.parametrize(
    ("text", "sent"),
    [
        pytest.param("alpha beta alpha", "text=alpha-,%20beta", id="leading-space-after-prefix"),
        pytest.param("alpha beta alpha", "text=beta%20,-alpha", id="trailing-space-before-suffix"),
        pytest.param("a  b", "text=%20", id="white-space-matching-twice"),
        pytest.param("a \tb", "text=%20,%09", id="white-space-start-and-end"),
    ],
)
def test_a_span_with_white_space_at_an_edge_is_refused(text: str, sent: str) -> None:
    """
    Arrange: a text and a directive whose span begins or ends with white space.
    Act: resolve the directive.
    Assert: it is refused for the white space, before any count of matches.
    """
    with pytest.raises(Blank):
        position(text, sent)


@pytest.mark.parametrize(
    ("text", "sent", "expected"),
    [
        pytest.param("alpha beta alpha", "text=%20-,beta", Position(start=6, end=10), id="space-in-prefix"),
        pytest.param("alpha beta alpha", "text=beta,-%20alpha", Position(start=6, end=10), id="space-in-suffix"),
        pytest.param("one two three", "text=one,three", Position(start=0, end=13), id="space-inside-the-span"),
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
    result = position(text, sent)

    assert result == expected
