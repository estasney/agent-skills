import json
from pathlib import Path

import pytest
from pydantic import JsonValue, TypeAdapter

from agent_skills_mcp.atlas.errors.base import ListRefused, Refusal
from agent_skills_mcp.atlas.errors.entities import NothingToEdit, TermsTaken
from agent_skills_mcp.atlas.errors.extraction import NoTextPrefix, Unmatched
from agent_skills_mcp.atlas.errors.inventory import ClosedRules, GitMissing, GitRefused
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.problems import Problem

from .files import survey_files
from .ranges import lease_next_range
from .reads import list_items, read_inventory
from .tools import call_tool, read_parameter_text


def fill_template(template: JsonValue, values: dict[str, JsonValue]) -> JsonValue:
    match template:
        case dict():
            return {key: fill_template(item, values) for key, item in template.items()}
        case list():
            return [fill_template(item, values) for item in template]
        case str() if template in values:
            return values[template]
        case _:
            return template


def fill_line(line: str, values: dict[str, JsonValue]) -> str:
    for key, value in values.items():
        line = line.replace(f'"{key}"', json.dumps(value)).replace(key, str(value))
    return line


def call_refused_tool(tool: str, arguments: JsonValue) -> tuple[bool, str]:
    failed, _, message = call_tool(tool, TypeAdapter(dict[str, JsonValue]).validate_python(arguments))
    return failed, message


def arrange_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, text: str) -> dict[str, JsonValue]:
    database, location = survey_files(tmp_path, {name: text})
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    return {
        "<location>": str(location),
        "<database>": str(database),
        "<elsewhere>": str(tmp_path / "elsewhere"),
        "<absent>": str(tmp_path / "absent"),
        "<text file>": str(location / name),
        "<range>": Letter.RANGE.format_id(lease_next_range(database).range),
        "<directives>": read_parameter_text("mark", "directives").partition("\n")[0].removesuffix("."),
    }


@pytest.mark.parametrize(("name", "text"), [("f.txt", "alpha beta gamma\n")])
@pytest.mark.parametrize(
    ("tool", "arguments", "line"),
    [
        pytest.param(
            "list_inventory",
            {"location": 3},
            "- location is 3. Input should be a valid string. Use a string.",
            id="wrong type",
        ),
        pytest.param(
            "tag_inventory",
            {"location": "<location>", "tags": [{"entry": "f.txt", "reason": "maybe"}]},
            "- tags[0].reason is \"maybe\". Input should be 'source', 'doc', 'config', 'data', "
            "'generated', 'vendored', 'test-data' or 'unknown'. Use one of \"source\", \"doc\", "
            '"config", "data", "generated", "vendored", "test-data", "unknown".',
            id="value outside the enum",
        ),
        pytest.param(
            "tag_inventory",
            {"location": "<location>", "tags": [{"reason": "doc"}]},
            "- tags[0].entry is missing. Use a string.",
            id="missing field",
        ),
        pytest.param(
            "tag_inventory",
            {"location": "<location>", "tags": [{"entry": "f.txt", "reason": "doc", "why": "x"}]},
            '- tags[0].why is "x". This field is not accepted here. Use only entry, reason.',
            id="extra field",
        ),
        pytest.param(
            "mark",
            {"directives": ["text=beta"]},
            "- range is missing. Use a string matching ^R[1-9][0-9]*$.",
            id="missing argument",
        ),
        pytest.param(
            "count_ranges",
            {"limit": 5},
            "- limit is 5. This field is not accepted here. Use no fields.",
            id="unknown argument",
        ),
        pytest.param(
            "commit",
            {"range": "M1"},
            "- range is \"M1\". String should match pattern '^R[1-9][0-9]*$'. Use a string matching ^R[1-9][0-9]*$.",
            id="pattern",
        ),
        pytest.param(
            "mark",
            {"range": "<range>", "directives": ["text=zeta"]},
            '- directives[0] is "text=zeta". It matches no text. Use <directives>.',
            id="directive matches nothing",
        ),
        pytest.param(
            "mark",
            {"range": "<range>", "directives": ["text=a"]},
            '- directives[0] is "text=a". It matches 5 places. Use <directives>.',
            id="directive matches several places",
        ),
        pytest.param(
            "mark",
            {"range": "<range>", "directives": ["beta"]},
            "- directives[0] is \"beta\". It does not start with 'text='. Use <directives>.",
            id="directive does not parse",
        ),
        pytest.param(
            "mark",
            {"range": "<range>", "directives": ["text=%20,-beta"]},
            '- directives[0] is "text=%20,-beta". Its text begins or ends with white space. Mark the name '
            "without it. Put the space in the prefix or suffix. Use <directives>.",
            id="directive marks white space",
        ),
        pytest.param(
            "resolve",
            {"range": "<range>", "decisions": [{"match": {"item": "M1", "entity": "ledger"}}]},
            "- decisions[0].match.entity is \"ledger\". String should match pattern '^Q[1-9][0-9]*$'. "
            "Use a string matching ^Q[1-9][0-9]*$.",
            id="match with a bad entity",
        ),
        pytest.param(
            "resolve",
            {"range": "<range>", "decisions": [{"create": {"item": "M1", "label": "ledger"}}]},
            "- decisions[0].create.description is missing. Use a string.",
            id="create without a description",
        ),
        pytest.param(
            "resolve",
            {"range": "<range>", "decisions": [{"match": {"item": "M1", "entity": "Q1"}, "why": "x"}]},
            '- decisions[0].why is "x". This field is not accepted here. Use only match.',
            id="match with an extra key",
        ),
        *(
            pytest.param(
                "resolve",
                {"range": "<range>", "decisions": [sent]},
                f"- decisions[0] is {json.dumps(sent)}. A decision has either the key match or the key "
                "create. Use an object with match (required) or an object with create (required).",
                id=f"decision with {name}",
            )
            for name, sent in [
                ("an unknown key", {"link": {"item": "M1"}}),
                ("both keys", {"match": {"item": "M1"}, "create": {"item": "M1"}}),
                ("no key", {}),
            ]
        ),
        pytest.param(
            "commit",
            {"range": "R99"},
            '- range is "R99". R99 is not a range that lease_range returned. Use an R id that lease_range returned.',
            id="range never leased",
        ),
        *(
            pytest.param(
                tool,
                {"range": number, **rest},
                f'- range is "{number}". {number} is {why}.',
                id=f"{tool} with {number}",
            )
            for number, why in [
                (
                    "R9223372036854775807",
                    "not a range that lease_range returned. Use an R id that lease_range returned",
                ),
                ("R9223372036854775808", "larger than any id can be. Use a string matching ^R[1-9][0-9]*$"),
            ]
            for tool, rest in [
                ("commit", {}),
                ("mark", {"directives": ["text=a"]}),
                ("resolve", {"decisions": [{"match": {"item": "M1", "entity": "Q1"}}]}),
            ]
        ),
        pytest.param(
            "revise",
            {"decisions": [{"match": {"item": "M9999999999999999999999999", "entity": "Q1"}}]},
            '- decisions[0].match.item is "M9999999999999999999999999". '
            "M9999999999999999999999999 is larger than any id can be. Use a string matching ^M[1-9][0-9]*$.",
            id="revise with an item id that no database holds",
        ),
        pytest.param(
            "resolve",
            {"range": "<range>", "decisions": []},
            '- range is "<range>". The mark stage of <range> is not committed. Commit it before you '
            "resolve. Use a range whose mark stage is committed.",
            id="resolve before the mark commit",
        ),
        pytest.param(
            "list_inventory",
            {"location": "<absent>"},
            '- location is "<absent>". There is no file or folder at <absent>. Use the path of an existing '
            "folder or file.",
            id="location does not exist",
        ),
        pytest.param(
            "list_inventory",
            {"location": "<database>"},
            '- location is "<database>". <database> is the database. The database is never part of a '
            "source. Use a folder or file other than the database.",
            id="location is the database",
        ),
        pytest.param(
            "list_inventory",
            {"location": "~nobodyhere/x"},
            '- location is "~nobodyhere/x". The home folder in ~nobodyhere/x is not known. Use the path of an '
            "existing folder or file.",
            id="list in an unknown home folder",
        ),
        pytest.param(
            "tag_inventory",
            {"location": "~nobodyhere/x", "tags": [{"entry": "f.txt", "reason": "doc"}]},
            '- location is "~nobodyhere/x". The home folder in ~nobodyhere/x is not known. Use the path of an '
            "existing folder or file.",
            id="tag in an unknown home folder",
        ),
    ],
)
def test_each_kind_of_error_is_one_plain_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    text: str,
    tool: str,
    arguments: dict[str, JsonValue],
    line: str,
) -> None:
    """
    Arrange: a surveyed folder with one text file, the database setting, and a call with one problem.
    Act: send the call through the MCP server.
    Assert: the call fails with a header and one line that names what was sent, what is wrong and what is accepted.
    """
    values = arrange_values(tmp_path, monkeypatch, name, text)
    expected = fill_line(line, values)

    failed, message = call_refused_tool(tool, fill_template(arguments, values))

    assert failed, f"{tool} accepted {arguments}"
    assert message == f"The call is refused and nothing changed. It has 1 problem.\n{expected}"


@pytest.mark.parametrize(("name", "text"), [("f.txt", "alpha beta gamma\n")])
@pytest.mark.parametrize(
    ("tool", "arguments", "lines"),
    [
        pytest.param(
            "tag_inventory",
            {
                "location": "<location>",
                "tags": [
                    {"entry": "f.txt", "reason": "doc"},
                    {"entry": "f.txt", "reason": "maybe"},
                    {"reason": "doc"},
                    {"entry": "f.txt", "reason": "doc", "why": "x"},
                ],
                "limit": 5,
            },
            [
                "- tags[1].reason is \"maybe\". Input should be 'source', 'doc', 'config', 'data', "
                "'generated', 'vendored', 'test-data' or 'unknown'. Use one of \"source\", \"doc\", "
                '"config", "data", "generated", "vendored", "test-data", "unknown".',
                "- tags[2].entry is missing. Use a string.",
                '- tags[3].why is "x". This field is not accepted here. Use only entry, reason.',
                "- limit is 5. This field is not accepted here. Use only location, tags.",
            ],
            id="tag call with four problems",
        ),
        pytest.param(
            "mark",
            {"range": "<range>", "directives": ["text=beta", "text=zeta", "beta", "text=zeta"]},
            [
                '- directives[1] is "text=zeta". It matches no text. Use <directives>.',
                "- directives[2] is \"beta\". It does not start with 'text='. Use <directives>.",
                '- directives[3] is "text=zeta". It matches no text. Use <directives>.',
            ],
            id="mark call with a bad directive sent twice",
        ),
        pytest.param(
            "resolve",
            {
                "range": "<range>",
                "decisions": [
                    {"match": {"item": "M1", "entity": "Q1"}},
                    {"match": {"item": "beta", "entity": "Q1"}},
                    {"create": {"item": "M1", "label": " ", "description": "a letter"}},
                ],
            },
            [
                "- decisions[1].match.item is \"beta\". String should match pattern '^M[1-9][0-9]*$'. Use "
                "a string matching ^M[1-9][0-9]*$.",
                '- decisions[2].create.label is " ". It must have a character that is not white space. Use a string.',
            ],
            id="resolve call with two bad decisions",
        ),
    ],
)
def test_a_call_with_several_problems_lists_each_and_changes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    text: str,
    tool: str,
    arguments: dict[str, JsonValue],
    lines: list[str],
) -> None:
    """
    Arrange: a surveyed folder with one untagged file, the database setting, and a call with one valid item and
    several problems, one of them sent twice.
    Act: send the call through the MCP server.
    Assert: the error has one line per bad item, and nothing is stored.
    """
    values = arrange_values(tmp_path, monkeypatch, name, text)
    database = tmp_path / "atlas.sqlite3"
    expected = [fill_line(line, values) for line in lines]

    failed, message = call_refused_tool(tool, fill_template(arguments, values))

    assert failed, f"the {tool} call was accepted"
    assert message.splitlines() == [
        f"The call is refused and nothing changed. It has {len(lines)} problems.",
        *expected,
    ]
    assert [row.reason for row in read_inventory(database, Path(str(values["<location>"])))] == [None]
    assert list_items(database) == []


@pytest.mark.parametrize("arguments", [{"location": "/x"}])
@pytest.mark.parametrize(
    ("error", "line"),
    [
        pytest.param(
            ClosedRules([Path("/x/.git"), Path("/x/.gitignore")]),
            '- location is "/x". This server cannot open /x/.git and /x/.gitignore, so it cannot tell what git '
            "ignores. Use it again after this server can open them.",
            id="closed rules",
        ),
        pytest.param(
            GitMissing(Path("/x")),
            '- location is "/x". git is not installed, so /x cannot be listed. Use a folder that git can read.',
            id="git not installed",
        ),
        pytest.param(
            GitRefused(Path("/x"), 128, "fatal: no"),
            '- location is "/x". git ended with exit code 128 for /x and wrote fatal: no. Use a folder that git can '
            "read.",
            id="git refused",
        ),
    ],
)
def test_a_refusal_says_what_is_wrong_and_what_is_accepted(
    arguments: dict[str, object], error: Refusal, line: str
) -> None:
    """
    Arrange: a refusal of the database or of the location.
    Act: list its problems for a call.
    Assert: it has one line that names what was sent or set, what is wrong and what is accepted.
    """
    [problem] = error.list_problems(arguments)

    assert problem.format_line() == line


@pytest.mark.parametrize(
    ("error", "said"),
    [
        (NothingToEdit(), "An edit needs a label, a description or aliases"),
        (TermsTaken(4), "Q4 already has this label and description"),
        (
            ListRefused({2: Unmatched(), 0: NoTextPrefix()}),
            "It does not start with 'text='. It matches no text.",
        ),
    ],
)
def test_a_refusal_reads_as_what_is_wrong(error: Refusal, said: str) -> None:
    """
    Arrange: a refusal of a whole call or of several items.
    Act: read it as text.
    Assert: it says what is wrong.
    """
    result = str(error)

    assert result == said


@pytest.mark.parametrize(
    ("problem", "expected"),
    [
        pytest.param(
            Problem(name="range", sent="missing", accepted="a string"),
            "- range is missing. Use a string.",
            id="nothing-more-to-say",
        ),
        pytest.param(
            Problem(name="location", sent='"/x"', wrong="git wrote a line.", accepted="another folder"),
            '- location is "/x". git wrote a line. Use another folder.',
            id="text-with-its-own-full-stop",
        ),
    ],
)
def test_a_problem_line_ends_each_sentence_once(problem: Problem, expected: str) -> None:
    """
    Arrange: a problem without a reason, or with a reason that has a full stop.
    Act: format its line.
    Assert: each sentence has one full stop.
    """
    result = problem.format_line()

    assert result == expected
