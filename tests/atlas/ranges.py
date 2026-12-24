from collections.abc import Sequence

import pytest

from agent_skills_mcp.atlas.models.extraction import Created, Leased, Matched, NothingLeft
from agent_skills_mcp.atlas.models.ids import Letter
from agent_skills_mcp.atlas.settings import Settings
from agent_skills_mcp.atlas.tools.extraction import commit, lease_range, mark, resolve

from .tools import run_tool


def lease_next_range(settings: Settings) -> Leased:
    match run_tool(settings, lease_range):
        case Leased() as leased:
            return leased
        case NothingLeft():
            pytest.fail("No range is left to lease")


def lease_every_range(settings: Settings) -> list[Leased]:
    found: list[Leased] = []
    while isinstance(leased := run_tool(settings, lease_range), Leased):
        found.append(leased)
    return found


def build_match(item: int, entity: int) -> Matched:
    return Matched.model_validate(
        {"match": {"item": Letter.ITEM.format_id(item), "entity": Letter.ENTITY.format_id(entity)}}
    )


def build_create(item: int, label: str, description: str) -> Created:
    return Created.model_validate(
        {"create": {"item": Letter.ITEM.format_id(item), "label": label, "description": description}}
    )


def mark_once(settings: Settings, leased: int, directive: str) -> object:
    return run_tool(settings, mark, leased, [directive]).result


def commit_once(settings: Settings, leased: int, _directive: str) -> object:
    return run_tool(settings, commit, leased)


def resolve_nothing(settings: Settings, leased: int, _directive: str) -> object:
    return run_tool(settings, resolve, leased, [])


def finish_range(settings: Settings, leased: Leased, directives: list[str], entity: int) -> int:
    [item] = run_tool(settings, mark, leased.range, directives).result
    run_tool(settings, commit, leased.range)
    run_tool(settings, resolve, leased.range, [build_match(item.id, entity)])
    run_tool(settings, commit, leased.range)
    return item.id


def create_mentioned_entities(settings: Settings, terms: Sequence[tuple[str, str]]) -> tuple[list[int], list[int]]:
    leased = lease_next_range(settings)
    items = [each.id for each in run_tool(settings, mark, leased.range, [f"text={name}" for name, _ in terms]).result]
    run_tool(settings, commit, leased.range)
    decided = run_tool(
        settings,
        resolve,
        leased.range,
        [build_create(item, name, description) for item, (name, description) in zip(items, terms, strict=True)],
    )
    run_tool(settings, commit, leased.range)
    return items, [each.entity for each in decided.decided]


def resolve_every_range(settings: Settings, directives: list[str], label: str | None, description: str) -> None:
    for leased in lease_every_range(settings):
        found = run_tool(
            settings, mark, leased.range, [each for each in directives if each.split("=")[1] in leased.text]
        ).result
        run_tool(settings, commit, leased.range)
        decisions: list[Matched | Created] = []
        for item in found:
            name = label or item.quotes[0]
            match [each.id for each in item.candidates if each.label == name]:
                case [entity]:
                    decisions.append(build_match(item.id, entity))
                case _:
                    decisions.append(build_create(item.id, name, description))
        run_tool(settings, resolve, leased.range, decisions)
        run_tool(settings, commit, leased.range)
