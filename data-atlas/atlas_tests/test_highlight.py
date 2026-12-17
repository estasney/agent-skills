import asyncio
import hashlib
import json
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import JsonValue, ValidationError

from data_atlas.highlight import (
    Decision,
    Highlight,
    Highlighted,
    Refused,
    Source,
    decide,
    highlight,
    layer_one,
    next_form,
    stored,
)
from data_atlas.inventory import Reason, Tag, survey, tag
from data_atlas.mcp import server


def located(tmp_path: Path, files: dict[str, str]) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(text.encode())
    return tmp_path / "ws", root


def inventoried(tmp_path: Path, files: dict[str, tuple[str, Reason]]) -> tuple[Path, Path]:
    workspace, repo = located(tmp_path, {name: text for name, (text, _) in files.items()})
    survey(workspace, repo)
    tag(workspace, repo, [Tag(entry=name, reason=reason) for name, (_, reason) in files.items()])
    return workspace, repo


def source() -> Source:
    return Source(path="f.txt", sha256="0")


def spans(text: str) -> list[tuple[int, int, str]]:
    return [(each.position.start, each.position.end, each.quote.exact) for each in layer_one(source(), text, 3)]


def test_runs_of_non_blank_lines() -> None:
    text = "a b\nc d\n\n\ne f\n"
    assert spans(text) == [(0, 7, "a b\nc d"), (10, 13, "e f")]


def test_whitespace_only_lines_are_blank() -> None:
    assert spans("one\n   \t\ntwo") == [(0, 3, "one"), (9, 12, "two")]


def test_position_slices_back_to_exact() -> None:
    text = "  x = 1\r\n  y = 2\r\n\r\n\tz\r\n"
    found = layer_one(source(), text, 3)
    assert [text[each.position.start : each.position.end] for each in found] == [each.quote.exact for each in found]
    assert [each.quote.exact for each in found] == ["x = 1\r\n  y = 2", "z"]


def test_blank_file_has_no_highlights() -> None:
    assert spans("\n \n\t\n") == []


def test_prefix_and_suffix_are_a_few_words() -> None:
    text = "one two three four\n\nfive\n\nsix seven eight nine"
    middle = layer_one(source(), text, 3)[1].quote
    assert (middle.prefix, middle.exact, middle.suffix) == ("two three four\n\n", "five", "\n\nsix seven eight")


def test_prefix_never_cuts_a_word() -> None:
    first, second = layer_one(source(), "hello world\n\nnext", 3)
    assert (first.quote.prefix, second.quote.prefix) == ("", "hello world\n\n")


def test_highlights_are_web_annotations_on_layer_one() -> None:
    dumped = layer_one(source(), "a", 3)[0].model_dump()
    assert dumped == {
        "type": "Annotation",
        "source": {"path": "f.txt", "sha256": "0"},
        "quote": {"type": "TextQuoteSelector", "exact": "a", "prefix": "", "suffix": ""},
        "position": {"type": "TextPositionSelector", "start": 0, "end": 1},
        "layer": 1,
    }


def shapes() -> list[dict[str, JsonValue]]:
    base: dict[str, JsonValue] = {
        "source": {"path": "f", "sha256": "0"},
        "quote": {"exact": "a", "prefix": "", "suffix": ""},
        "position": {"start": 0, "end": 1},
    }
    return [
        {**base, "layer": 2},
        {**base, "note": "x"},
        {**base, "position": {"start": -1, "end": 1}},
        {**base, "quote": {"exact": "a", "prefix": "", "suffix": "", "score": 1}},
    ]


@pytest.mark.parametrize("raw", shapes(), ids=["layer", "extra-field", "negative", "extra-selector-field"])
def test_highlight_shape_is_closed(raw: dict[str, JsonValue]) -> None:
    with pytest.raises(ValidationError):
        Highlight.model_validate(raw)


def test_decision_is_closed() -> None:
    with pytest.raises(ValidationError):
        Decision.model_validate({"kind": "code", "by": "person"})


def test_only_kept_entries_in_inventory_order(tmp_path: Path) -> None:
    workspace, repo = inventoried(
        tmp_path,
        {
            "b.py": ("x = 1\n", Reason.SOURCE),
            "a.md": ("# A\n", Reason.DOC),
            "gen.js": ("y\n", Reason.GENERATED),
            "lib/v.py": ("z\n", Reason.VENDORED),
        },
    )
    assert [each.entry for each in highlight(workspace, repo).files] == ["a.md", "b.py"]


def test_source_carries_path_and_sha256(tmp_path: Path) -> None:
    workspace, repo = inventoried(tmp_path, {"a.py": ("x\n\ny\n", Reason.SOURCE)})
    [file] = highlight(workspace, repo).files
    assert file.source == Source(path="a.py", sha256=hashlib.sha256(b"x\n\ny\n").hexdigest())
    assert all(each.source == file.source for each in file.highlights)


def test_incomplete_inventory_is_refused(tmp_path: Path) -> None:
    workspace, repo = located(tmp_path, {"a.py": "x", "b.py": "y"})
    survey(workspace, repo)
    tag(workspace, repo, [Tag(entry="a.py", reason=Reason.SOURCE)])
    with pytest.raises(Refused, match=r"b\.py"):
        highlight(workspace, repo)


def test_keep_is_a_setting(tmp_path: Path) -> None:
    workspace, repo = inventoried(tmp_path, {"a.py": ("x\n", Reason.SOURCE), "g.js": ("y\n", Reason.GENERATED)})
    (workspace / "settings.toml").write_text('keep = ["generated"]\n')
    assert [each.entry for each in highlight(workspace, repo).files] == ["g.js"]


def test_highlighted_file_left_as_is(tmp_path: Path) -> None:
    workspace, repo = inventoried(tmp_path, {"a.py": ("x\n", Reason.SOURCE)})
    first = highlight(workspace, repo)
    (repo / "a.py").write_text("changed\n\nmore\n")
    assert highlight(workspace, repo) == first


def test_next_form_shows_path_and_highlights(tmp_path: Path) -> None:
    workspace, repo = inventoried(tmp_path, {"a.py": ("x = 1\n\ny = 2\n", Reason.SOURCE), "b.md": ("hi\n", Reason.DOC)})
    shown = next_form(workspace, repo)
    assert shown.model_dump() == {"form": {"entry": "a.py", "highlights": ["x = 1", "y = 2"]}, "left": 2}


def test_kind_stored_as_model_decision_and_next_follows(tmp_path: Path) -> None:
    workspace, repo = inventoried(tmp_path, {"a.py": ("x\n", Reason.SOURCE), "b.md": ("hi\n", Reason.DOC)})
    after_a = decide(workspace, repo, "a.py", "code")
    assert after_a.model_dump() == {"form": {"entry": "b.md", "highlights": ["hi"]}, "left": 1}
    assert decide(workspace, repo, "b.md", "doc").model_dump() == {"form": None, "left": 0}
    assert [each.kind for each in stored(workspace, repo).files] == [Decision(kind="code"), Decision(kind="doc")]


@pytest.mark.parametrize(
    ("entry", "kind", "message"),
    [("a.py", "script", "not one of"), ("zzz.py", "code", "not a kept file"), ("a.py", "Code", "not one of")],
)
def test_bad_kind_call_refused_and_nothing_stored(tmp_path: Path, entry: str, kind: str, message: str) -> None:
    workspace, repo = inventoried(tmp_path, {"a.py": ("x\n", Reason.SOURCE)})
    highlight(workspace, repo)
    with pytest.raises(Refused, match=message):
        decide(workspace, repo, entry, kind)
    assert [each.kind for each in stored(workspace, repo).files] == [None]


def test_kind_not_decided_twice(tmp_path: Path) -> None:
    workspace, repo = inventoried(tmp_path, {"a.py": ("x\n", Reason.SOURCE)})
    highlight(workspace, repo)
    decide(workspace, repo, "a.py", "code")
    with pytest.raises(Refused, match="already"):
        decide(workspace, repo, "a.py", "doc")


def test_kind_enum_is_a_setting(tmp_path: Path) -> None:
    workspace, repo = inventoried(tmp_path, {"a.py": ("x\n", Reason.SOURCE)})
    (workspace / "settings.toml").write_text('kinds = ["notebook"]\n')
    highlight(workspace, repo)
    with pytest.raises(Refused, match="notebook"):
        decide(workspace, repo, "a.py", "code")
    decide(workspace, repo, "a.py", "notebook")
    assert stored(workspace, repo).files[0].kind == Decision(kind="notebook")


def test_store_is_per_location(tmp_path: Path) -> None:
    workspace, one = inventoried(tmp_path / "one", {"a.py": ("x\n", Reason.SOURCE)})
    _, two = inventoried(tmp_path / "two", {"b.py": ("y\n", Reason.SOURCE)})
    survey(workspace, two)
    tag(workspace, two, [Tag(entry="b.py", reason=Reason.SOURCE)])
    highlight(workspace, one)
    highlight(workspace, two)
    assert [each.entry for each in stored(workspace, one).files] == ["a.py"]
    assert [each.entry for each in stored(workspace, two).files] == ["b.py"]


def test_stored_files_round_trip_closed(tmp_path: Path) -> None:
    workspace, repo = inventoried(tmp_path, {"a.py": ("x\n", Reason.SOURCE)})
    [file] = highlight(workspace, repo).files
    assert Highlighted.model_validate_json(file.model_dump_json()) == file


async def model_session(workspace: Path, repo: Path) -> tuple[JsonValue, bool, str, JsonValue]:
    place = {"workspace": str(workspace), "location": str(repo)}
    async with Client(server()) as client:
        form = await client.call_tool("highlight_next", place)
        refused = await client.call_tool(
            "highlight_kind", {**place, "entry": "a.py", "kind": "poem"}, raise_on_error=False
        )
        done = await client.call_tool("highlight_kind", {**place, "entry": "a.py", "kind": "code"})
        message = json.dumps([getattr(each, "text", "") for each in refused.content])
        return form.structured_content, refused.is_error, message, done.structured_content


def test_tools_round_trip_with_mocked_model(tmp_path: Path) -> None:
    workspace, repo = inventoried(tmp_path, {"a.py": ("x = 1\n", Reason.SOURCE)})
    form, refused, message, done = asyncio.run(model_session(workspace, repo))
    assert form == {"form": {"entry": "a.py", "highlights": ["x = 1"]}, "left": 1}
    assert refused
    assert "not one of" in message
    assert done == {}
    assert stored(workspace, repo).files[0].kind == Decision(kind="code")


async def tool_schemas() -> dict[str, dict[str, JsonValue]]:
    async with Client(server()) as client:
        return {tool.name: tool.input_schema for tool in await client.list_tools() if tool.name.startswith("highlight")}


def test_two_lean_tools() -> None:
    schemas = asyncio.run(tool_schemas())
    assert set(schemas) == {"highlight_next", "highlight_kind"}
    assert set(json.dumps(schemas["highlight_kind"]).split('"properties"')[1].split('"required"')[0].split('"')) >= {
        "workspace",
        "location",
        "entry",
        "kind",
    }
