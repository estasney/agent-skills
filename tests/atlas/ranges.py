from pathlib import Path

from agent_skills_mcp.atlas.decisions import Created, Match, Matched, New
from agent_skills_mcp.atlas.leasing import Leased, NothingLeft
from agent_skills_mcp.atlas.mcp import commit_range, lease_range, mark_range, resolve_range

from .files import survey_files
from .tools import run_tool


def lease_every_range(database: Path) -> list[Leased]:
    found: list[Leased] = []
    while True:
        try:
            found.append(run_tool(database, lease_range))
        except NothingLeft:
            return found


def build_match(item: str, entity: str) -> Matched:
    return Matched(match=Match(item=item, entity=entity))


def mark_once(database: Path, leased: str, directive: str) -> object:
    return run_tool(database, mark_range, leased, [directive])


def commit_once(database: Path, leased: str, _directive: str) -> object:
    return run_tool(database, commit_range, leased)


def finish_range(database: Path, leased: Leased, directives: list[str], entity: str) -> str:
    [item] = run_tool(database, mark_range, leased.range, directives)
    run_tool(database, commit_range, leased.range)
    run_tool(database, resolve_range, leased.range, [build_match(item.id, entity)])
    run_tool(database, commit_range, leased.range)
    return item.id


def resolve_every_range(database: Path, directives: list[str], label: str | None, description: str) -> None:
    for leased in lease_every_range(database):
        found = run_tool(
            database, mark_range, leased.range, [each for each in directives if each.split("=")[1] in leased.text]
        )
        run_tool(database, commit_range, leased.range)
        decisions: list[Matched | Created] = []
        for item in found:
            name = label or item.quotes[0]
            match [each.id for each in item.candidates if each.label == name]:
                case [entity]:
                    decisions.append(build_match(item.id, entity))
                case _:
                    decisions.append(Created(create=New(item=item.id, label=name, description=description)))
        run_tool(database, resolve_range, leased.range, decisions)
        run_tool(database, commit_range, leased.range)


def fill_database(folder: Path) -> tuple[Path, Path]:
    database, location = survey_files(
        folder, {"a.sql": "a\nsee ledger\n", "b.sql": "see orders\n", "c.bin": b"\x00\xff"}
    )
    resolve_every_range(database, ["text=ledger", "text=orders"], None, "a database table")
    return database, location
