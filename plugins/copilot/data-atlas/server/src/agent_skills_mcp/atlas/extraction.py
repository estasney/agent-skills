from collections.abc import Sequence
from typing import assert_never

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas import models, tables
from agent_skills_mcp.atlas.directives import Directive, find_directive_places
from agent_skills_mcp.atlas.models import Stage
from agent_skills_mcp.atlas.queries.names import select_similar_names
from agent_skills_mcp.atlas.settings import Settings


def read_range_work(session: Session, settings: Settings, text_range: tables.Range) -> models.RangeWork:
    return models.RangeWork(
        range=text_range.id,
        stage=text_range.stage,
        path=text_range.file.path,
        line=text_range.line,
        text=text_range.text,
        items=[describe_item_with_candidates(session, settings, item) for item in text_range.undecided],
    )


def describe_item_with_candidates(session: Session, settings: Settings, item: tables.Item) -> models.ItemWithCandidates:
    similar = select_similar_names(item.key, settings.similarity, settings.candidate_limit)
    candidates = dict.fromkeys(name.entity for name in session.scalars(similar))
    return models.ItemWithCandidates(
        id=item.id,
        quotes=item.quotes,
        candidates=[
            models.Candidate(id=entity.id, label=entity.label, description=entity.description) for entity in candidates
        ],
    )


def mark_names(
    session: Session, settings: Settings, text_range: tables.Range, directives: Sequence[Directive]
) -> models.NamesMarked:
    """Store a mention for each directive that matches one place. The reply names each directive that does not."""
    if text_range.stage is not Stage.mark:
        raise ValueError(f"The range is at stage {text_range.stage}. It takes marks at stage {Stage.mark} only")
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
        items=[describe_item_with_candidates(session, settings, item) for item in marked.values()],
        unmatched=unmatched,
    )


def resolve_items(
    session: Session, text_range: tables.Range, decisions: Sequence[models.Decision]
) -> models.ItemsResolved:
    if text_range.stage is not Stage.resolve:
        raise ValueError(f"The range is at stage {text_range.stage}. It takes decisions at stage {Stage.resolve} only")
    own = select(tables.Item).where(tables.Item.range_id == text_range.id)
    decided = [
        decide_item(session, session.scalars(own.where(tables.Item.id == decision.item)).one(), decision)
        for decision in decisions
    ]
    return models.ItemsResolved(decided=decided, undecided=[item.id for item in text_range.undecided])


def revise_done_items(session: Session, decisions: Sequence[models.Decision]) -> list[models.ItemDecided]:
    finished = select(tables.Item).join(tables.Range).where(tables.Range.stage == Stage.done)
    return [
        decide_item(session, session.scalars(finished.where(tables.Item.id == decision.item)).one(), decision)
        for decision in decisions
    ]


def decide_item(session: Session, item: tables.Item, decision: models.Decision) -> models.ItemDecided:
    """Make the item the entity of the decision. The entity gets each quote of the item as a name."""
    entity = choose_entity(session, decision)
    item.entity = entity
    for quote in item.quotes:
        entity.add_name(quote)
    session.flush()
    return models.ItemDecided(item=item.id, entity=entity.id)


def choose_entity(session: Session, decision: models.Decision) -> tables.Entity:
    """The entity that a decision names. A create with the label and the description of an entity is that entity."""
    match decision:
        case models.MatchDecision(entity=chosen):
            return session.get_one(tables.Entity, chosen).merge_target
        case models.CreateDecision(label=label, description=description):
            same = session.scalars(
                select(tables.Entity).where(tables.Entity.label == label, tables.Entity.description == description)
            ).one_or_none()
            return tables.Entity(label, description) if same is None else same.merge_target
        case _ as never:
            assert_never(never)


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
