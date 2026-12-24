from datetime import UTC, datetime
from typing import Annotated

from pydantic import Field
from sqlalchemy import Engine

from agent_skills_mcp.atlas.deps import CallSettings, ReadingEngine, WritingEngine
from agent_skills_mcp.atlas.extraction.decisions import resolve_items, revise_items
from agent_skills_mcp.atlas.extraction.leases import count_chunks, lease_chunk
from agent_skills_mcp.atlas.extraction.marks import mark_directives
from agent_skills_mcp.atlas.extraction.ranges import commit_stage
from agent_skills_mcp.atlas.models.base import Results
from agent_skills_mcp.atlas.models.changes import build_worker_agent
from agent_skills_mcp.atlas.models.extraction import (
    Committed,
    Counts,
    Decided,
    Decision,
    Item,
    Leased,
    NothingLeft,
    Resolved,
)
from agent_skills_mcp.atlas.models.ids import SentRange
from agent_skills_mcp.atlas.settings import RangeSearchSettings


def lease_range(
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
) -> Leased | NothingLeft:
    """
    Lease the next range of text that needs work.
    The reply has the R id of the range and its stage.
    It also has the absolute path of the file and the text.
    At stage `resolve` it has the items to decide.
    The lease is the permission to write to the range.
    Each successful call on the range renews the lease.
    The reply says `nothing_left` when no range is left.
    """
    with engine.begin() as connection:
        return lease_chunk(connection, settings, datetime.now(UTC))


def mark(
    range: SentRange,
    directives: Annotated[
        list[str],
        Field(
            description="text directives in the form `text=[prefix-,]start[,end][,-suffix]` "
            "that each match exactly one place in the range.\n"
            'Percent-encode white space and the characters `%` `-` `,` `&` `"` `<` `>` and `` ` `` in each term.\n'
            "Other characters may stay as they are.\n"
            "Add a prefix or a suffix to tell occurrences apart.\n"
            "The marked text does not begin or end with white space.\n"
            "That white space goes in the prefix or the suffix.\n"
            "An empty list marks nothing."
        ),
    ],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
) -> Results[Item]:
    """
    Mark names in the text of a leased range.
    The reply has one M item per name with its quotes and its candidate entities.
    Call it again to mark more names.
    """
    with engine.begin() as connection:
        return Results(result=mark_directives(connection, settings, range, directives, datetime.now(UTC)))


def resolve(
    range: SentRange,
    decisions: Annotated[
        list[Decision], Field(description="decisions on items of this range, at most one per item in a call")
    ],
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
) -> Resolved:
    """
    Decide which entity each item of a range is.
    A create is refused when an entity already has that label and description, and the error gives its id.
    The reply lists the items that are still undecided.
    Call it again to decide more items or to change a decision.
    """
    with engine.begin() as connection:
        return resolve_items(connection, build_worker_agent(), settings, range, decisions, datetime.now(UTC))


def commit(
    range: SentRange,
    settings: RangeSearchSettings = CallSettings,
    engine: Engine = WritingEngine,
) -> Committed:
    """
    Close the current stage of a range.
    At the mark stage its marks become the items to resolve.
    At the resolve stage the range is done.
    The commit of the resolve stage is refused while an item has no decision from this lease.
    When a lease ends before the commit, the next lease starts that stage again.
    The entities and mentions already stored stay.
    """
    with engine.begin() as connection:
        return commit_stage(connection, settings, range, datetime.now(UTC))


def revise(
    decisions: Annotated[
        list[Decision], Field(description="decisions on items of finished ranges, at most one per item in a call")
    ],
    engine: Engine = WritingEngine,
) -> Results[Decided]:
    """
    Change the decision on an item of a finished range.
    It needs no lease.
    The old decision stays in the history.
    """
    with engine.begin() as connection:
        return Results(result=revise_items(connection, build_worker_agent(), decisions, datetime.now(UTC)))


def count_ranges(
    engine: Engine = ReadingEngine,
) -> Counts:
    """
    Count the ranges in each state.
    The reply names the states.
    It also counts the text files that it read before and that the last survey or a lease found changed, gone or unreadable.
    """
    with engine.begin() as connection:
        return count_chunks(connection, datetime.now(UTC))
