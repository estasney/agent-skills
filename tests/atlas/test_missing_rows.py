from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import Connection, delete

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import MissingRow
from agent_skills_mcp.atlas.inventory import Reason
from agent_skills_mcp.atlas.mcp import count_ranges, lease_range, tag_inventory
from agent_skills_mcp.atlas.records import EntityId
from agent_skills_mcp.atlas.tagging import Tag

from .files import survey_files
from .reads import find_inventoried
from .tools import call_store, open_store, run_tool


def delete_label(connection: Connection, path: str) -> EntityId | None:
    entity = find_inventoried(connection, path)
    connection.execute(delete(orm.Label).where(orm.Label.entity == entity))
    return entity


def delete_listed_text(connection: Connection, path: str) -> EntityId | None:
    entity = find_inventoried(connection, path)
    connection.execute(delete(orm.ListedText).where(orm.ListedText.file == entity))
    return entity


@pytest.mark.parametrize("tool", [count_ranges, lease_range])
@pytest.mark.parametrize(
    ("remove", "table"),
    [
        pytest.param(delete_label, "label", id="label"),
        pytest.param(delete_listed_text, "listed_text", id="listed-text"),
    ],
)
@pytest.mark.parametrize(("contents", "broken"), [({"first.txt": "ledger", "second.txt": "orders"}, "first.txt")])
def test_a_file_with_a_missing_row_is_an_error(
    tmp_path: Path,
    contents: dict[str, str],
    broken: str,
    remove: Callable[[Connection, str], EntityId | None],
    table: str,
    tool: Callable[..., object],
) -> None:
    """
    Arrange: two surveyed text files. The database has no label or no text flag for the first one.
    Act: ask for the status, or lease a range.
    Assert: the call fails and names the table and the file.
    """
    database, location = survey_files(tmp_path, contents)
    entity = call_store(open_store(database), remove, str(location / broken))

    with pytest.raises(MissingRow) as refused:
        run_tool(database, tool)

    assert (refused.value.table, refused.value.entity) == (table, entity)


@pytest.mark.parametrize(("contents", "broken"), [({"first.txt": "ledger", "second.txt": "orders"}, "first.txt")])
def test_tags_for_a_file_without_a_label_are_an_error(tmp_path: Path, contents: dict[str, str], broken: str) -> None:
    """
    Arrange: a surveyed folder with two files. The database has no label for the first one.
    Act: tag both files.
    Assert: the call fails and names the table and the file.
    """
    database, location = survey_files(tmp_path, contents)
    entity = call_store(open_store(database), delete_label, str(location / broken))
    tags = [Tag(entry=entry, reason=Reason.SOURCE) for entry in contents]

    with pytest.raises(MissingRow) as refused:
        run_tool(database, tag_inventory, str(location), tags)

    assert (refused.value.table, refused.value.entity) == ("label", entity)
