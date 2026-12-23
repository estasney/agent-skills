import asyncio
import json
import sqlite3
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import JsonValue, TypeAdapter

from data_atlas.editing import EmptyEntity, UnknownAlias, UnknownStatement
from data_atlas.entities import Redirected
from data_atlas.leasing import Leased
from data_atlas.mcp import build_server
from data_atlas.tools import read_first_sentence, read_tool_texts
from data_atlas.wording import describe_error

from .commands import lease_range, survey
from .commands import list_items as items
from .commands import read_inventory as inventory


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
    async with Client(build_server()) as client:
        result = await client.call_tool(
            tool, TypeAdapter(dict[str, JsonValue]).validate_python(arguments), raise_on_error=False
        )
        return result.is_error, "\n".join(getattr(each, "text", "") for each in result.content)


def read_parameter_text(tool: str, parameter: str) -> str:
    return read_first_sentence(read_tool_texts().find_tool(tool).parameters[parameter])


def arrange_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, text: str) -> dict[str, JsonValue]:
    database = tmp_path / "atlas.sqlite3"
    location = tmp_path / "repo"
    location.mkdir()
    (location / name).write_text(text)
    (tmp_path / "elsewhere").mkdir()
    survey(database, location)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    got: Leased = lease_range(database)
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
            "- location: sent 3. Problem: Input should be a valid string. Accepted: a string.",
            id="wrong type",
        ),
        pytest.param(
            "inventory_tag",
            {"location": "<location>", "tags": [{"entry": "f.txt", "reason": "maybe"}]},
            "- tags[0].reason: sent \"maybe\". Problem: Input should be 'source', 'doc', 'config', 'data', "
            "'generated', 'vendored', 'test-data' or 'unknown'. Accepted: one of \"source\", \"doc\", \"config\", "
            '"data", "generated", "vendored", "test-data", "unknown".',
            id="value outside the enum",
        ),
        pytest.param(
            "inventory_tag",
            {"location": "<location>", "tags": [{"reason": "doc"}]},
            "- tags[0].entry: sent nothing. Problem: Field required. Accepted: a string.",
            id="missing field",
        ),
        pytest.param(
            "inventory_tag",
            {"location": "<location>", "tags": [{"entry": "f.txt", "reason": "doc", "why": "x"}]},
            '- tags[0].why: sent "x". Problem: Extra inputs are not permitted. Accepted: only entry, reason.',
            id="extra field",
        ),
        pytest.param(
            "mark",
            {"directives": ["text=beta"]},
            "- range: sent nothing. Problem: Missing required argument. Accepted: a string, matching ^R[1-9][0-9]*$.",
            id="missing argument",
        ),
        pytest.param(
            "status",
            {"limit": 5},
            "- limit: sent 5. Problem: Unexpected keyword argument. Accepted: no fields.",
            id="unknown argument",
        ),
        pytest.param(
            "commit",
            {"range": "M1"},
            "- range: sent \"M1\". Problem: String should match pattern '^R[1-9][0-9]*$'. "
            "Accepted: a string, matching ^R[1-9][0-9]*$.",
            id="pattern",
        ),
        pytest.param(
            "mark",
            {"range": "<range>", "directives": ["text=zeta"]},
            '- directives[0]: sent "text=zeta". Problem: it matches no text. Accepted: <directives>.',
            id="directive matches nothing",
        ),
        pytest.param(
            "mark",
            {"range": "<range>", "directives": ["text=a"]},
            '- directives[0]: sent "text=a". Problem: it matches 5 places. Accepted: <directives>.',
            id="directive matches several places",
        ),
        pytest.param(
            "mark",
            {"range": "<range>", "directives": ["beta"]},
            "- directives[0]: sent \"beta\". Problem: it does not start with 'text='. Accepted: <directives>.",
            id="directive does not parse",
        ),
        pytest.param(
            "mark",
            {"range": "<range>", "directives": ["text=%20,-beta"]},
            '- directives[0]: sent "text=%20,-beta". Problem: its text begins or ends with white space; mark the '
            "name without it, and put the space in the prefix or suffix. "
            "Accepted: <directives>.",
            id="directive marks white space",
        ),
        pytest.param(
            "resolve",
            {"range": "<range>", "decisions": [{"match": {"item": "M1", "entity": "ledger"}}]},
            '- decisions[0].match.entity: sent "ledger". Problem: String should match pattern '
            "'^[PQ][1-9][0-9]*$'. Accepted: a string, matching ^[PQ][1-9][0-9]*$.",
            id="match with a bad entity",
        ),
        pytest.param(
            "resolve",
            {"range": "<range>", "decisions": [{"create": {"item": "M1", "label": "ledger"}}]},
            "- decisions[0].create.description: sent nothing. Problem: Field required. Accepted: a string.",
            id="create without a description",
        ),
        pytest.param(
            "resolve",
            {"range": "<range>", "decisions": [{"match": {"item": "M1", "entity": "Q3"}, "why": "x"}]},
            '- decisions[0].why: sent "x". Problem: Extra inputs are not permitted. Accepted: only match.',
            id="match with an extra key",
        ),
        *(
            pytest.param(
                "resolve",
                {"range": "<range>", "decisions": [sent]},
                f"- decisions[0]: sent {json.dumps(sent)}. Problem: A decision has either the key match or the key "
                "create. Accepted: an object with match (required) or an object with create (required).",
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
            '- range: sent "R99". Problem: R99 is not a range that lease_range returned. '
            "Accepted: an R id that lease_range returned.",
            id="range never leased",
        ),
        pytest.param(
            "lease_range",
            {},
            "- lease_range: sent a call. Problem: no range is left to lease: every range of a text file is held or "
            "done. Accepted: a call while status counts a range not leased.",
            id="nothing left",
        ),
        pytest.param(
            "resolve",
            {"range": "<range>", "decisions": []},
            '- range: sent "<range>". Problem: the mark stage of <range> is not committed; commit it before '
            "resolve. Accepted: a range whose mark stage is committed.",
            id="resolve before the mark commit",
        ),
        pytest.param(
            "inventory_list",
            {"location": "<absent>"},
            '- location: sent "<absent>". Problem: <absent>. Accepted: the path of an existing folder or file.',
            id="location does not exist",
        ),
        pytest.param(
            "inventory_list",
            {"location": "<database>"},
            '- location: sent "<database>". Problem: location <database> is the database; the database is never '
            "part of a source. Accepted: a folder or file other than the database.",
            id="location is the database",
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
    assert message == f"Refused; nothing changed. 1 problem, one per line:\n{expected}"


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
                "- tags[1].reason: sent \"maybe\". Problem: Input should be 'source', 'doc', 'config', 'data', "
                "'generated', 'vendored', 'test-data' or 'unknown'. Accepted: one of \"source\", \"doc\", "
                '"config", "data", "generated", "vendored", "test-data", "unknown".',
                "- tags[2].entry: sent nothing. Problem: Field required. Accepted: a string.",
                '- tags[3].why: sent "x". Problem: Extra inputs are not permitted. Accepted: only entry, reason.',
                "- limit: sent 5. Problem: Unexpected keyword argument. Accepted: only location, tags.",
            ],
            id="tag call with four problems",
        ),
        pytest.param(
            "mark",
            {"range": "<range>", "directives": ["text=beta", "text=zeta", "beta", "text=zeta"]},
            [
                '- directives[1]: sent "text=zeta". Problem: it matches no text. Accepted: <directives>.',
                "- directives[2]: sent \"beta\". Problem: it does not start with 'text='. Accepted: <directives>.",
                '- directives[3]: sent "text=zeta". Problem: it matches no text. Accepted: <directives>.',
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
                "- decisions[1].match.item: sent \"beta\". Problem: String should match pattern '^M[1-9][0-9]*$'. "
                "Accepted: a string, matching ^M[1-9][0-9]*$.",
                '- decisions[2].create.label: sent " ". Problem: it must have a character that is not '
                "white space. Accepted: a string.",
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
    assert message.splitlines() == [f"Refused; nothing changed. {len(lines)} problems, one per line:", *expected]
    assert [row.reason for row in inventory(database, Path(str(values["<location>"])))] == [None]
    assert items(database) == []


@pytest.mark.parametrize(("name", "text"), [("f.txt", "alpha beta gamma\n")])
@pytest.mark.parametrize(
    ("setting", "line"),
    [
        pytest.param(
            "",
            "- DATA_ATLAS_DATABASE: sent nothing. Problem: DATA_ATLAS_DATABASE is not set. "
            "Accepted: the path of a Data Atlas database file, or of one that does not exist yet.",
            id="not set",
        ),
        pytest.param(
            "<elsewhere>",
            '- DATA_ATLAS_DATABASE: sent "<elsewhere>". Problem: DATA_ATLAS_DATABASE names <elsewhere>, which is a '
            "folder. Accepted: the path of a Data Atlas database file, or of one that does not exist yet.",
            id="a folder",
        ),
        pytest.param(
            "<text file>",
            '- DATA_ATLAS_DATABASE: sent "<text file>". Problem: DATA_ATLAS_DATABASE names <text file>, which is '
            "not a SQLite database file. Accepted: the path of a Data Atlas database file, or of one that does not "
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
    assert message == f"Refused; nothing changed. 1 problem, one per line:\n{fill_line(line, values)}"


@pytest.mark.parametrize(("name", "text"), [("f.txt", "alpha beta gamma\n")])
@pytest.mark.parametrize("table", ["CREATE TABLE notes (body TEXT)"])
@pytest.mark.parametrize(
    "line",
    [
        '- DATA_ATLAS_DATABASE: sent "<other>". Problem: <other> is a SQLite database of another program, not of '
        "Data Atlas: it has no application id, no Data Atlas base setting, and these tables and indexes: notes. "
        "Accepted: the path of a Data Atlas database file, or of one that does not exist yet."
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
        == f"Refused; nothing changed. 1 problem, one per line:\n{fill_line(line, {'<other>': str(other.resolve())})}"
    )


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        pytest.param(Redirected("Q5", "Q4"), "Q5 was merged into Q4", id="redirected"),
        pytest.param(
            EmptyEntity(), "a new entity needs a label, a description, an alias or a statement", id="empty-entity"
        ),
        pytest.param(UnknownStatement("Q5", ["S9"]), "Q5 has no statements ['S9']", id="unknown-statement"),
        pytest.param(UnknownAlias("Q5", ["zeta"]), "Q5 has no aliases ['zeta']", id="unknown-alias"),
    ],
)
def test_an_edit_error_reads_as_a_sentence(error: Exception, expected: str) -> None:
    """
    Arrange: an error of an edit, which carries only ids and values.
    Act: describe it.
    Assert: the text is a sentence with those values.
    """
    result = describe_error(error)

    assert result == expected
