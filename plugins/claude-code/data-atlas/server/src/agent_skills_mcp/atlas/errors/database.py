from collections.abc import Collection, Mapping
from pathlib import Path
from typing import override

from agent_skills_mcp.atlas.errors.base import AtlasError, Refusal
from agent_skills_mcp.models.settings import describe_atlas_database
from agent_skills_mcp.problems import Problem, format_value


class DatabaseRefused(Refusal):
    def __init__(self, database: Path, wrong: str, accepted: str) -> None:
        super().__init__(wrong)
        self.database = database
        self.accepted = accepted

    @override
    def list_problems(self, arguments: Mapping[str, object]) -> list[Problem]:
        return [
            Problem(
                name="atlas_database",
                sent=format_value(str(self.database)),
                wrong=self.wrong,
                accepted=self.accepted,
            )
        ]


class NoDatabase(DatabaseRefused):
    def __init__(self, database: Path) -> None:
        super().__init__(database, f"There is no database at {database}", describe_atlas_database())


class NoFolder(DatabaseRefused):
    def __init__(self, database: Path) -> None:
        super().__init__(
            database,
            f"There is no folder at {database.parent}, so no database can be made in it",
            describe_atlas_database(),
        )


class ForeignDatabase(DatabaseRefused):
    def __init__(self, database: Path, expected: int, stamp: int, names: Collection[str]) -> None:
        has_stamp = f"Its application id is {stamp}" if stamp else "It has no application id"
        has_names = f"Its tables and indexes are {', '.join(sorted(names))}" if names else "It has no tables or indexes"
        super().__init__(
            database,
            f"{database} does not have the application id of Data Atlas, which is {expected}. {has_stamp}. {has_names}",
            describe_atlas_database(),
        )


class UnknownRevision(DatabaseRefused):
    def __init__(self, database: Path, revision: str | None) -> None:
        found = "It has no revision" if revision is None else f"This version does not know its revision {revision}"
        super().__init__(
            database,
            f"Another version of Data Atlas wrote {database}. {found}",
            "a database that this version made, or this one with the version of Data Atlas that wrote it",
        )


class DatabaseFailure(AtlasError):
    def __init__(self, database: Path, reason: object) -> None:
        super().__init__(f"{database} cannot be used. {reason}")
        self.reason = reason


class BrokenKey(DatabaseFailure):
    def __init__(self, database: Path, table: str, row: int | None) -> None:
        super().__init__(database, f"Row {row} of the table {table} points at a row that is not there")
