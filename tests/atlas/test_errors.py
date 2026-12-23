import asyncio
import json
import sqlite3
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import JsonValue, TypeAdapter

from agent_skills_mcp.atlas.chunks import RangeDone, Stage
from agent_skills_mcp.atlas.committing import Undecided
from agent_skills_mcp.atlas.database import ForeignDatabase
from agent_skills_mcp.atlas.editing import EmptyEntity, UnknownStatement
from agent_skills_mcp.atlas.entities import Redirected
from agent_skills_mcp.atlas.ids import UnknownEntity
from agent_skills_mcp.atlas.leasing import Leased
from agent_skills_mcp.atlas.ownership import DatabaseSigns
from agent_skills_mcp.atlas.tools import read_first_sentence, read_tool_texts
from agent_skills_mcp.atlas.wording import describe_error
from agent_skills_mcp.problems import Problem
from tests.replies import join_text

from .reads import list_items, read_inventory
from .tools import build_environment_server, build_tools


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


async def call_refused_tool(tool: str, arguments: JsonValue) -> tuple[bool, str]:
    async with Client(build_environment_server()) as client:
        result = await client.call_tool(
            tool, TypeAdapter(dict[str, JsonValue]).validate_python(arguments), raise_on_error=False
        )
        return result.is_error, join_text(result.content)


def read_parameter_text(tool: str, parameter: str) -> str:
    return read_first_sentence(read_tool_texts().find_tool(tool).parameters[parameter])


def arrange_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, text: str) -> dict[str, JsonValue]:
    database = tmp_path / "atlas.sqlite3"
    location = tmp_path / "repo"
    location.mkdir()
    (location / name).write_text(text)
    (tmp_path / "elsewhere").mkdir()
    build_tools(database).list_inventory(str(location))
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    got: Leased = build_tools(database).lease_range()
    return {
        "<location>": str(location),
        "<database>": str(database),
        "<elsewhere>": str(tmp_path / "elsewhere"),
        "<absent>": str(tmp_path / "absent"),
        "<text file>": str(location / name),
        "<range>": got.range,
        "<directives>": read_parameter_text("mark", "directives"),
    }


@pytest.mark.parametrize(("name", "text"), [("f.txt", "alpha beta gamma\n")])
@pytest.mark.parametrize(
    ("tool", "arguments", "line"),
    [
        pytest.param(
            "inventory_list",
            {"location": 3},
            "- location is 3. Input should be a valid string. Use a string.",
            id="wrong type",
        ),
        pytest.param(
            "inventory_tag",
            {"location": "<location>", "tags": [{"entry": "f.txt", "reason": "maybe"}]},
            "- tags[0].reason is \"maybe\". Input should be 'source', 'doc', 'config', 'data', "
            "'generated', 'vendored', 'test-data' or 'unknown'. Use one of \"source\", \"doc\", "
            '"config", "data", "generated", "vendored", "test-data", "unknown".',
            id="value outside the enum",
        ),
        pytest.param(
            "inventory_tag",
            {"location": "<location>", "tags": [{"reason": "doc"}]},
            "- tags[0].entry is missing. Use a string.",
            id="missing field",
        ),
        pytest.param(
            "inventory_tag",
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
            "status",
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
            "- decisions[0].match.entity is \"ledger\". String should match pattern '^[PQ][1-9][0-9]*$'. "
            "Use a string matching ^[PQ][1-9][0-9]*$.",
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
            {"range": "<range>", "decisions": [{"match": {"item": "M1", "entity": "Q3"}, "why": "x"}]},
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
                f'- range is "{number}". {number} is not a range that lease_range returned. '
                "Use an R id that lease_range returned.",
                id=f"{tool} with a range id that no database holds",
            )
            for number in ["R9999999999999999999999999"]
            for tool, rest in [
                ("commit", {}),
                ("mark", {"directives": ["text=a"]}),
                ("resolve", {"decisions": [{"match": {"item": "M1", "entity": "Q3"}}]}),
            ]
        ),
        pytest.param(
            "revise",
            {"decisions": [{"match": {"item": "M9999999999999999999999999", "entity": "Q3"}}]},
            '- decisions[0] is {"match": {"item": "M9999999999999999999999999", "entity": "Q3"}}. '
            "M9999999999999999999999999 is not an item in the database. Use an M id of an item of a finished range.",
            id="revise with an item id that no database holds",
        ),
        pytest.param(
            "lease_range",
            {},
            "- lease_range is refused. No range is left to lease. Every range of a text file is held or "
            "done. Use it again when status counts a range that is not leased.",
            id="nothing left",
        ),
        pytest.param(
            "resolve",
            {"range": "<range>", "decisions": []},
            '- range is "<range>". The mark stage of <range> is not committed. Commit it before you '
            "resolve. Use a range whose mark stage is committed.",
            id="resolve before the mark commit",
        ),
        pytest.param(
            "inventory_list",
            {"location": "<absent>"},
            '- location is "<absent>". There is no file or folder at <absent>. Use the path of an existing '
            "folder or file.",
            id="location does not exist",
        ),
        pytest.param(
            "inventory_list",
            {"location": "<database>"},
            '- location is "<database>". <database> is the database. The database is never part of a '
            "source. Use a folder or file other than the database.",
            id="location is the database",
        ),
        pytest.param(
            "inventory_list",
            {"location": "~nobodyhere/x"},
            '- location is "~nobodyhere/x". The home folder in ~nobodyhere/x is not known. Use the path of an '
            "existing folder or file.",
            id="list in an unknown home folder",
        ),
        pytest.param(
            "inventory_tag",
            {"location": "~nobodyhere/x", "tags": [{"entry": "f.txt", "reason": "doc"}]},
            '- location is "~nobodyhere/x". The home folder in ~nobodyhere/x is not known. Use a location that '
            "inventory_list has surveyed.",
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

    failed, message = asyncio.run(call_refused_tool(tool, fill_template(arguments, values)))

    assert failed, f"{tool} accepted {arguments}"
    assert message == f"The call is refused and nothing changed. It has 1 problem.\n{expected}"


@pytest.mark.parametrize(("name", "text"), [("f.txt", "alpha beta gamma\n")])
@pytest.mark.parametrize(
    ("tool", "arguments", "lines"),
    [
        pytest.param(
            "inventory_tag",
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
                    {"match": {"item": "M1", "entity": "Q3"}},
                    {"match": {"item": "beta", "entity": "Q3"}},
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

    failed, message = asyncio.run(call_refused_tool(tool, fill_template(arguments, values)))

    assert failed, f"the {tool} call was accepted"
    assert message.splitlines() == [
        f"The call is refused and nothing changed. It has {len(lines)} problems.",
        *expected,
    ]
    assert [row.reason for row in read_inventory(database, Path(str(values["<location>"])))] == [None]
    assert list_items(database) == []


@pytest.mark.parametrize(("name", "text"), [("f.txt", "alpha beta gamma\n")])
@pytest.mark.parametrize(
    ("setting", "line"),
    [
        pytest.param(
            "",
            "- atlas_database is missing. Use the path of a Data Atlas database file or of one that "
            "does not exist yet.",
            id="not set",
        ),
        pytest.param(
            "<elsewhere>",
            '- atlas_database is "<elsewhere>". <elsewhere> is a folder. '
            "Use the path of a Data Atlas database file or of one that does not exist yet.",
            id="a folder",
        ),
        pytest.param(
            "<text file>",
            '- atlas_database is "<text file>". <text file> is not a SQLite '
            "database file. Use the path of a Data Atlas database file or of one that does not "
            "exist yet.",
            id="not a database",
        ),
    ],
)
@pytest.mark.parametrize(("tool", "arguments"), [("inventory_list", {"location": "<location>"}), ("status", {})])
def test_a_bad_database_setting_is_one_plain_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    text: str,
    setting: str,
    line: str,
    tool: str,
    arguments: dict[str, JsonValue],
) -> None:
    """
    Arrange: a surveyed folder with one text file, and DATA_ATLAS_DATABASE unset, naming a folder, or naming a file
    that is not a database.
    Act: call a tool on the folder through the MCP server.
    Assert: the call fails with one line that names the setting, its value and what is accepted.
    """
    values = arrange_values(tmp_path, monkeypatch, name, text)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(fill_template(setting, values)))

    failed, message = asyncio.run(call_refused_tool(tool, fill_template(arguments, values)))

    assert failed, f"{tool} accepted the setting {setting!r}"
    assert message == f"The call is refused and nothing changed. It has 1 problem.\n{fill_line(line, values)}"


@pytest.mark.parametrize(("name", "text"), [("f.txt", "alpha beta gamma\n")])
@pytest.mark.parametrize("table", ["CREATE TABLE notes (body TEXT)"])
@pytest.mark.parametrize(
    "line",
    [
        '- atlas_database is "<other>". <other> is a SQLite database of another program. It has no '
        "application id. It has no Data Atlas base setting. Its tables and indexes are notes. Use the path "
        "of a Data Atlas database file or of one that does not exist yet."
    ],
)
@pytest.mark.parametrize(("tool", "arguments"), [("inventory_list", {"location": "<location>"}), ("status", {})])
def test_a_database_of_another_program_is_one_plain_line(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    text: str,
    table: str,
    line: str,
    tool: str,
    arguments: dict[str, JsonValue],
) -> None:
    """
    Arrange: a surveyed folder with one text file, and DATA_ATLAS_DATABASE naming a SQLite file with another
    program's table.
    Act: call a tool on the folder through the MCP server.
    Assert: the call fails with one line that names the setting, the file and what is accepted.
    """
    values = arrange_values(tmp_path, monkeypatch, name, text)
    other = tmp_path / "other.sqlite3"
    with sqlite3.connect(other) as connection:
        connection.execute(table)
    connection.close()
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(other))

    failed, message = asyncio.run(call_refused_tool(tool, fill_template(arguments, values)))

    assert failed, f"{tool} accepted a database of another program"
    assert (
        message
        == f"The call is refused and nothing changed. It has 1 problem.\n{fill_line(line, {'<other>': str(other.resolve())})}"
    )


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        pytest.param(Redirected("Q5", "Q4"), "Q5 was merged into Q4", id="redirected"),
        pytest.param(
            EmptyEntity(), "A new entity needs a label, a description, an alias or a statement", id="empty-entity"
        ),
        pytest.param(UnknownStatement("Q5", ["S9"]), "Q5 has no statements ['S9']", id="unknown-statement"),
        pytest.param(UnknownEntity("Q999"), "Q999 is not an entity in the database", id="unknown-entity"),
        pytest.param(
            ForeignDatabase(Path("/x.db"), DatabaseSigns(stamp=7, names=frozenset(), atlas_base=False)),
            "/x.db is a SQLite database of another program. Its application id is 7 and the Data Atlas id is "
            "1145132108. It has no Data Atlas base setting. It has no tables or indexes",
            id="stamped-empty-database",
        ),
        pytest.param(
            RangeDone("R1", (Stage.MARK, Stage.RESOLVE)),
            "R1 is done. Its mark and resolve stages are committed",
            id="range-done",
        ),
        pytest.param(
            Undecided("R1", ["M1", "M2"]), "This lease has no decision for M1, M2 of R1", id="undecided-items"
        ),
    ],
)
def test_an_error_reads_as_a_sentence(error: Exception, expected: str) -> None:
    """
    Arrange: an error, which carries only ids and values.
    Act: describe it.
    Assert: the text is a sentence with those values.
    """
    result = describe_error(error)

    assert result == expected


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
