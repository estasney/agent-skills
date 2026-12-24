from collections.abc import Sequence
from pathlib import Path

from agent_skills_mcp.atlas.errors.base import ArgumentRefused
from agent_skills_mcp.atlas.models.changes import Created
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.problems import format_value


class LocationRefused(ArgumentRefused):
    def __init__(self, wrong: str, accepted: str) -> None:
        super().__init__("location", wrong, accepted)


class NotSurveyed(LocationRefused):
    def __init__(self, location: Path) -> None:
        super().__init__(f"{location} has not been surveyed", "a location that list_inventory has surveyed")


class PathTaken(LocationRefused):
    def __init__(self, entity: int, terms: Created) -> None:
        held = Letter.ENTITY.format_id(entity)
        super().__init__(
            f"{held} already has the label {format_value(terms.label)} and the description "
            f"{format_value(terms.description)}, which the inventory gives to that path",
            f"this location again after edit_entity gives {held} another label or description. "
            "Or use a location without that path",
        )


class NoHome(LocationRefused):
    def __init__(self, location: Path) -> None:
        super().__init__(f"The home folder in {location} is not known", "the path of an existing folder or file")


class NoLocation(LocationRefused):
    def __init__(self, location: Path) -> None:
        super().__init__(f"There is no file or folder at {location}", "the path of an existing folder or file")


class DatabaseLocation(LocationRefused):
    def __init__(self, location: Path) -> None:
        super().__init__(
            f"{location} is the database. The database is never part of a source",
            "a folder or file other than the database",
        )


class ClosedRules(LocationRefused):
    def __init__(self, paths: Sequence[Path]) -> None:
        super().__init__(
            f"This server cannot open {' and '.join(str(path) for path in paths)}, so it cannot tell what git ignores",
            "it again after this server can open them",
        )


class GitMissing(LocationRefused):
    def __init__(self, location: Path) -> None:
        super().__init__(f"git is not installed, so {location} cannot be listed", "a folder that git can read")


class GitRefused(LocationRefused):
    def __init__(self, location: Path, code: int, output: str) -> None:
        super().__init__(
            f"git ended with exit code {code} for {location} and wrote {output}", "a folder that git can read"
        )
