from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from tests.atlas.conftest import Atlas


def test_a_linked_file_is_part_of_the_details_of_its_entity(
    atlas: Atlas, folder: Path, finished: dict[str, str]
) -> None:
    """
    Arrange: a file in the inventory, and an entity.
    Act: link the file to the entity, then get the entity.
    Assert: the entity has the file with its path.
    """
    path = str(folder / "docs" / "orders.md")

    atlas("edit_entity", entity=finished["orders"], change={"kind": "link_files", "files": [path]})

    [found] = atlas("get_entities", entities=[finished["orders"]])["result"]
    assert found["files"] == [{"path": path}]


def test_a_link_to_a_file_of_another_entity_is_refused(atlas: Atlas, folder: Path, finished: dict[str, str]) -> None:
    """
    Arrange: a file linked to one entity.
    Act: link it to another entity.
    Assert: the call fails and names the entity that has the file, and that entity keeps the file.
    """
    path = str(folder / "docs" / "orders.md")
    atlas("edit_entity", entity=finished["orders"], change={"kind": "link_files", "files": [path]})

    with pytest.raises(ToolError, match=f"orders\\.md is linked to {finished['orders']}"):
        atlas("edit_entity", entity=finished["SalesOrderHeader"], change={"kind": "link_files", "files": [path]})

    [first] = atlas("get_entities", entities=[finished["orders"]])["result"]
    assert [file["path"] for file in first["files"]] == [path]


def test_an_unlink_removes_the_file_from_its_entity(atlas: Atlas, folder: Path, finished: dict[str, str]) -> None:
    """
    Arrange: a file linked to an entity.
    Act: unlink it, then unlink it again.
    Assert: the entity has no file, and the second call fails and names the path.
    """
    path = str(folder / "docs" / "orders.md")
    atlas("edit_entity", entity=finished["orders"], change={"kind": "link_files", "files": [path]})

    atlas("edit_entity", entity=finished["orders"], change={"kind": "unlink_files", "files": [path]})

    [found] = atlas("get_entities", entities=[finished["orders"]])["result"]
    assert found["files"] == []
    with pytest.raises(ToolError, match=r"orders\.md is not linked to this entity"):
        atlas("edit_entity", entity=finished["orders"], change={"kind": "unlink_files", "files": [path]})


def test_a_link_to_a_path_outside_the_inventory_fails(atlas: Atlas, folder: Path, finished: dict[str, str]) -> None:
    """
    Arrange: an entity, and a path that the inventory does not have.
    Act: link the path to the entity.
    Assert: the call fails and names the path.
    """
    with pytest.raises(ToolError, match=r"missing\.md is not a file in the inventory"):
        atlas(
            "edit_entity",
            entity=finished["orders"],
            change={"kind": "link_files", "files": [str(folder / "missing.md")]},
        )
