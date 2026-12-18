import asyncio
import json
import sqlite3
from pathlib import Path

import pytest
from fastmcp import Client
from pydantic import JsonValue, TypeAdapter

from data_atlas.annotate import Text, read, staged
from data_atlas.inventory import inventory, survey
from data_atlas.mcp import server


def filled(template: JsonValue, values: dict[str, JsonValue]) -> JsonValue:
    match template:
        case dict():
            return {key: filled(item, values) for key, item in template.items()}
        case list():
            return [filled(item, values) for item in template]
        case str() if template in values:
            return values[template]
        case _:
            return template


def written(line: str, values: dict[str, JsonValue]) -> str:
    for key, value in values.items():
        line = line.replace(f'"{key}"', json.dumps(value)).replace(key, str(value))
    return line


async def refusal(tool: str, arguments: JsonValue) -> tuple[bool, str]:
    async with Client(server()) as client:
        result = await client.call_tool(
            tool, TypeAdapter(dict[str, JsonValue]).validate_python(arguments), raise_on_error=False
        )
        return result.is_error, "\n".join(getattr(each, "text", "") for each in result.content)


def arranged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, text: str) -> dict[str, JsonValue]:
    database = tmp_path / "atlas.sqlite3"
    location = tmp_path / "repo"
    location.mkdir()
    (location / name).write_text(text)
    (tmp_path / "elsewhere").mkdir()
    survey(database, location)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(database))
    got: Text = read(database, location, name)
    return {
        "<location>": str(location),
        "<database>": str(database),
        "<elsewhere>": str(tmp_path / "elsewhere"),
        "<absent>": str(tmp_path / "absent"),
        "<text file>": str(location / name),
        "<version>": got.version,
        "<start>": got.start,
        "<end>": got.end,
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
            "annotate_read",
            {"location": "<location>"},
            "- path: sent nothing. Problem: Missing required argument. Accepted: a string.",
            id="missing argument",
        ),
        pytest.param(
            "annotate_files",
            {"location": "<location>", "limit": 5},
            "- limit: sent 5. Problem: Unexpected keyword argument. Accepted: only location.",
            id="unknown argument",
        ),
        pytest.param(
            "annotate_mark",
            {
                "location": "<location>",
                "path": "f.txt",
                "version": "abc",
                "start": "<start>",
                "end": "<end>",
                "fragments": ["text=beta"],
            },
            "- version: sent \"abc\". Problem: String should match pattern '^[0-9a-f]{64}$'. "
            "Accepted: a string, matching ^[0-9a-f]{64}$.",
            id="pattern",
        ),
        pytest.param(
            "annotate_mark",
            {
                "location": "<location>",
                "path": "f.txt",
                "version": "<version>",
                "start": "<start>",
                "end": "<end>",
                "fragments": ["text=zeta"],
            },
            '- fragments[0]: sent "text=zeta". Problem: it matches no text. '
            "Accepted: a text directive that matches exactly one place in the range.",
            id="fragment matches nothing",
        ),
        pytest.param(
            "annotate_mark",
            {
                "location": "<location>",
                "path": "f.txt",
                "version": "<version>",
                "start": "<start>",
                "end": "<end>",
                "fragments": ["beta"],
            },
            "- fragments[0]: sent \"beta\". Problem: it does not start with 'text='. "
            "Accepted: a text directive, text=[prefix-,]start[,end][,-suffix], with each term percent-encoded.",
            id="fragment is not a directive",
        ),
        pytest.param(
            "annotate_read",
            {"location": "<location>", "path": "g.txt"},
            '- path: sent "g.txt". Problem: g.txt is not a file in the listing of <location>. '
            "Accepted: a path that annotate_files lists for this location.",
            id="path not listed",
        ),
        pytest.param(
            "annotate_files",
            {"location": "<elsewhere>"},
            '- location: sent "<elsewhere>". Problem: not surveyed: <elsewhere>. '
            "Accepted: a location that inventory_list has surveyed.",
            id="location not surveyed",
        ),
        pytest.param(
            "inventory_list",
            {"location": "<location>"},
            '- location: sent "<location>". Problem: already surveyed: <location>. '
            "Accepted: a location that is not surveyed yet.",
            id="location already surveyed",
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
    values = arranged(tmp_path, monkeypatch, name, text)
    expected = written(line, values)

    failed, message = asyncio.run(refusal(tool, filled(arguments, values)))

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
            "annotate_mark",
            {
                "location": "<location>",
                "path": "f.txt",
                "version": "<version>",
                "start": "<start>",
                "end": "<end>",
                "fragments": ["text=beta", "text=zeta", "beta", "text=zeta"],
            },
            [
                '- fragments[1]: sent "text=zeta". Problem: it matches no text. '
                "Accepted: a text directive that matches exactly one place in the range.",
                "- fragments[2]: sent \"beta\". Problem: it does not start with 'text='. "
                "Accepted: a text directive, text=[prefix-,]start[,end][,-suffix], with each term percent-encoded.",
                '- fragments[3]: sent "text=zeta". Problem: it matches no text. '
                "Accepted: a text directive that matches exactly one place in the range.",
            ],
            id="mark call with a bad fragment sent twice",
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
    values = arranged(tmp_path, monkeypatch, name, text)
    database = tmp_path / "atlas.sqlite3"

    failed, message = asyncio.run(refusal(tool, filled(arguments, values)))

    assert failed, f"the {tool} call was accepted"
    assert message.splitlines() == [f"Refused; nothing changed. {len(lines)} problems, one per line:", *lines]
    assert [row.reason for row in inventory(database, Path(str(values["<location>"])))] == [None]
    assert staged(database) == []


@pytest.mark.parametrize(("name", "text"), [("f.txt", "alpha beta gamma\n")])
@pytest.mark.parametrize(
    ("setting", "line"),
    [
        pytest.param(
            "",
            "- DATA_ATLAS_DATABASE: sent nothing. Problem: DATA_ATLAS_DATABASE is not set; it names the database "
            "file. Accepted: the path of a Data Atlas database file, or of one that does not exist yet.",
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
@pytest.mark.parametrize("tool", ["inventory_list", "annotate_files"])
def test_a_bad_database_setting_is_one_plain_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, text: str, setting: str, line: str, tool: str
) -> None:
    """
    Arrange: a surveyed folder with one text file, and DATA_ATLAS_DATABASE unset, naming a folder, or naming a file
    that is not a database.
    Act: call a tool on the folder through the MCP server.
    Assert: the call fails with one line that names the setting, its value and what is accepted.
    """
    values = arranged(tmp_path, monkeypatch, name, text)
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(filled(setting, values)))

    failed, message = asyncio.run(refusal(tool, filled({"location": "<location>"}, values)))

    assert failed, f"{tool} accepted the setting {setting!r}"
    assert message == f"Refused; nothing changed. 1 problem, one per line:\n{written(line, values)}"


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
@pytest.mark.parametrize("tool", ["inventory_list", "annotate_files"])
def test_a_database_of_another_program_is_one_plain_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, text: str, table: str, line: str, tool: str
) -> None:
    """
    Arrange: a surveyed folder with one text file, and DATA_ATLAS_DATABASE naming a SQLite file with another
    program's table.
    Act: call a tool on the folder through the MCP server.
    Assert: the call fails with one line that names the setting, the file and what is accepted.
    """
    values = arranged(tmp_path, monkeypatch, name, text)
    other = tmp_path / "other.sqlite3"
    with sqlite3.connect(other) as connection:
        connection.execute(table)
    connection.close()
    monkeypatch.setenv("DATA_ATLAS_DATABASE", str(other))

    failed, message = asyncio.run(refusal(tool, filled({"location": "<location>"}, values)))

    assert failed, f"{tool} accepted a database of another program"
    assert (
        message
        == f"Refused; nothing changed. 1 problem, one per line:\n{written(line, {'<other>': str(other.resolve())})}"
    )
