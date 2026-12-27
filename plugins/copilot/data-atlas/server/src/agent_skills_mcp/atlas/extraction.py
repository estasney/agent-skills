from collections.abc import Sequence
from dataclasses import dataclass
from itertools import groupby
from operator import attrgetter
from typing import assert_never

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas import models, tables
from agent_skills_mcp.atlas.directives import Directive, find_directive_places
from agent_skills_mcp.atlas.entities import find_similar_entities
from agent_skills_mcp.atlas.models import Stage
from agent_skills_mcp.atlas.settings import Settings


@dataclass(frozen=True)
class ItemDecision:
    """A decision whose item and entity are in the session. A new entity has no id before the flush."""

    item: tables.Item
    entity: tables.Entity


def read_range_work(session: Session, settings: Settings, text_range: tables.Range) -> models.RangeWork:
    return models.RangeWork(
        range=text_range.id,
        stage=text_range.stage,
        path=text_range.file.path,
        line=text_range.line,
        text=text_range.text,
        items=describe_items_with_candidates(session, settings, text_range.undecided),
    )


def describe_items_with_candidates(
    session: Session, settings: Settings, items: Sequence[tables.Item]
) -> list[models.ItemWithCandidates]:
    similar = find_similar_entities(session, settings, [item.key for item in items])
    candidates = {key: list(group) for key, group in groupby(similar, key=attrgetter("key"))}
    return [
        models.ItemWithCandidates(
            id=item.id,
            quotes=item.quotes,
            candidates=[
                models.Candidate(
                    id=similar.entity.id, label=similar.entity.label, description=similar.entity.description
                )
                for similar in candidates.get(item.key, [])
            ],
        )
        for item in items
    ]


def mark_names(
    session: Session, settings: Settings, text_range: tables.Range, directives: Sequence[Directive]
) -> models.NamesMarked:
    """Store a mention for each directive that matches one place. The reply names each directive that does not."""
    marked: dict[str, tables.Item] = {}
    unmatched: list[models.UnmatchedDirective] = []
    for directive in directives:
        match find_directive_places(text_range.text, directive):
            case [place]:
                item = text_range.add_mention(place.start, place.stop)
                marked[item.key] = item
            case places:
                unmatched.append(models.UnmatchedDirective(directive=directive.root, places=len(places)))
    session.flush()
    return models.NamesMarked(
        items=describe_items_with_candidates(session, settings, list(marked.values())),
        unmatched=unmatched,
    )


def decide_items(session: Session, decisions: Sequence[ItemDecision]) -> list[models.ItemDecided]:
    """Make each item the entity of its decision. The entity gets each quote of the item as a name."""
    for decision in decisions:
        decision.item.entity = decision.entity
        for quote in decision.item.quotes:
            decision.entity.add_name(quote)
    session.flush()
    return [models.ItemDecided(item=decision.item.id, entity=decision.entity.id) for decision in decisions]


def resolve_items(
    session: Session, text_range: tables.Range, decisions: Sequence[ItemDecision]
) -> models.ItemsResolved:
    decided = decide_items(session, decisions)
    return models.ItemsResolved(decided=decided, undecided=[item.id for item in text_range.undecided])


def commit_range_stage(text_range: tables.Range) -> models.StageCommitted | models.ItemsUndecided:
    match text_range.stage, text_range.undecided:
        case Stage.mark, _:
            text_range.stage = Stage.resolve
        case Stage.resolve, []:
            text_range.stage = Stage.done
        case Stage.resolve, undecided:
            return models.ItemsUndecided(undecided=[item.id for item in undecided])
        case Stage.done, _:
            raise ValueError("The range is done")
        case _ as never:
            assert_never(never)
    return models.StageCommitted(range=text_range.id, stage=text_range.stage)


def list_ranges_by_stage(session: Session) -> models.RangesListed:
    current = select(tables.Range.id).where(tables.Range.is_current)
    done = select(func.count()).select_from(current.where(tables.Range.stage == Stage.done).subquery())
    return models.RangesListed(
        to_mark=list(session.scalars(current.where(tables.Range.stage == Stage.mark))),
        to_resolve=list(session.scalars(current.where(tables.Range.stage == Stage.resolve))),
        done=session.scalars(done).one(),
    )
