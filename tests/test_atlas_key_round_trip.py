from pathlib import Path

import pytest

from agent_skills_mcp.atlas.refs import key_of, parse_key
from tests.atlas_db import locate_project
from tests.conftest import ToolCaller


@pytest.mark.parametrize("name", ["Größe: [A/B] 10% v.2", "dataset: Amount (net)", "Ünïcode_Name.v1 [x]"])
def test_every_key_that_the_server_prints_reads_back(tmp_path: Path, call_tool: ToolCaller, name: str) -> None:
    """
    Arrange: a thing of each kind that `atlas_declare` declares, each named with ':', '/', '%', '.', brackets,
    blanks or letters outside ASCII.
    Act: find the things by a word of the name, then look up each key that the find prints.
    Assert: each kind is found or declared; each printed key reads back to itself, and the lookup of each key
    answers with the key.
    """
    project = locate_project(call_tool, tmp_path)
    escaped = name.replace("%", "%25").replace("/", "%2F")
    statements = [
        {"kind": "system", "ref": f"system:{escaped}"},
        {"kind": "codebase", "ref": f"codebase:{escaped}"},
        {"kind": "dataset", "ref": f"dataset:{escaped}/{escaped}"},
        {"kind": "field", "ref": f"field:{escaped}/{escaped}/{escaped}"},
        {"kind": "process", "ref": f"process:system:{escaped}/{escaped}"},
        {"kind": "concept", "ref": f"concept:{escaped}"},
        {"kind": "rule", "ref": f"rule:{escaped}", "description": "A rule."},
        {"kind": "glossary", "ref": f"glossary:{escaped}", "name": name},
        {"kind": "category", "ref": f"category:{escaped}/{escaped}", "name": name},
        {"kind": "classification", "ref": f"classification:{escaped}", "name": name, "description": "A label."},
        {"kind": "open_element", "ref": f"widget:{escaped}"},
    ]
    declared = call_tool(
        "atlas_declare",
        {
            "project": project,
            "statements": statements,
            "origin": "user",
            "content": "Each kind once.",
            "agent": "claude",
            "model": "opus",
        },
    )

    found = call_tool("atlas_find", {"text": name.split(maxsplit=1)[0].rstrip(":")})
    printed = [line.split(" | ")[0] for line in found.splitlines() if " | " in line]
    classification = key_of(parse_key(f"classification:{escaped}"))
    answers = {key: call_tool("atlas_about", {"key": key}) for key in [*printed, classification]}

    assert declared == f"Recorded {len(statements)} claims."
    assert {key.split(":")[0] for key in printed} >= {
        "system",
        "codebase",
        "dataset",
        "field",
        "process",
        "concept",
        "rule",
        "glossary",
        "category",
        "widget",
    }
    assert all(key_of(parse_key(key)) == key for key in answers)
    assert all(key in answer for key, answer in answers.items())
