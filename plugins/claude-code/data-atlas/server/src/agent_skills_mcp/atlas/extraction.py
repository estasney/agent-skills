import time
from collections.abc import Sequence
from typing import assert_never

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas import models, tables
from agent_skills_mcp.atlas.directives import Directive, find_directive_places
from agent_skills_mcp.atlas.models import Stage
from agent_skills_mcp.atlas.queries.names import select_similar_names
from agent_skills_mcp.atlas.queries.ranges import select_free_ranges
from agent_skills_mcp.atlas.settings import Settings


def lease_next_range(session: Session, settings: Settings) -> models.LeasedRange | models.NothingLeft:
    """Lease the first range with work that no agent holds."""
    now = int(time.time())
    free = session.scalars(select_free_ranges(now)).first()
    match free:
        case None:
            return models.NothingLeft()
        case tables.Range() as leased:
            leased.held_until = now + settings.lease_seconds
            return models.LeasedRange(
                range=leased.id,
                stage=leased.stage,
                path=leased.file.path,
                line=leased.line,
                text=leased.text,
                items=[describe_item_with_candidates(session, settings, item) for item in leased.undecided],
            )
        case _ as never:
            assert_never(never)


def renew_range_lease(session: Session, settings: Settings, leased: models.RangeId) -> tables.Range | models.LeaseEnded:
    """The range of a lease that has not ended, with its lease renewed."""
    held = session.get_one(tables.Range, leased)
    now = int(time.time())
    if held.held_until is None or held.held_until <= now:
        return models.LeaseEnded()
    held.held_until = now + settings.lease_seconds
    return held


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
    session: Session, settings: Settings, leased: models.RangeId, directives: Sequence[Directive]
) -> models.NamesMarked | models.LeaseEnded:
    """Store a mention for each directive that matches one place. The reply names each directive that does not."""
    match renew_range_lease(session, settings, leased):
        case models.LeaseEnded() as ended:
            return ended
        case tables.Range(stage=Stage.mark) as held:
            marked: dict[str, tables.Item] = {}
            unmatched: list[models.UnmatchedDirective] = []
            for directive in directives:
                match find_directive_places(held.text, directive):
                    case [place]:
                        item = held.add_mention(place.start, place.stop)
                        marked[item.key] = item
                    case places:
                        unmatched.append(models.UnmatchedDirective(directive=directive.root, places=len(places)))
            session.flush()
            return models.NamesMarked(
                items=[describe_item_with_candidates(session, settings, item) for item in marked.values()],
                unmatched=unmatched,
            )
        case tables.Range() as held:
            raise ValueError(f"The range is at stage {held.stage}. It takes marks at stage {Stage.mark} only")
        case _ as never:
            assert_never(never)


def resolve_items(
    session: Session, settings: Settings, leased: models.RangeId, decisions: Sequence[models.Decision]
) -> models.ItemsResolved | models.LeaseEnded:
    match renew_range_lease(session, settings, leased):
        case models.LeaseEnded() as ended:
            return ended
        case tables.Range(stage=Stage.resolve) as held:
            own = select(tables.Item).where(tables.Item.range_id == held.id)
            decided = [
                decide_item(session, session.scalars(own.where(tables.Item.id == decision.item)).one(), decision)
                for decision in decisions
            ]
            return models.ItemsResolved(decided=decided, undecided=[item.id for item in held.undecided])
        case tables.Range() as held:
            raise ValueError(f"The range is at stage {held.stage}. It takes decisions at stage {Stage.resolve} only")
        case _ as never:
            assert_never(never)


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


def commit_range_stage(
    session: Session, settings: Settings, leased: models.RangeId
) -> models.StageCommitted | models.ItemsUndecided | models.LeaseEnded:
    match renew_range_lease(session, settings, leased):
        case models.LeaseEnded() as ended:
            return ended
        case tables.Range(stage=Stage.mark) as held:
            held.stage = Stage.resolve
        case tables.Range(stage=Stage.resolve, undecided=[]) as held:
            held.stage = Stage.done
        case tables.Range(stage=Stage.resolve) as held:
            return models.ItemsUndecided(undecided=[item.id for item in held.undecided])
        case tables.Range():
            raise ValueError("The range is done. Call lease_range for new work")
        case _ as never:
            assert_never(never)
    return models.StageCommitted(range=held.id, stage=held.stage)


def count_ranges_by_state(session: Session) -> models.RangeCounts:
    state = case(
        (tables.Range.stage == Stage.done, "done"),
        (tables.Range.held_until > int(time.time()), "held"),
        (tables.Range.stage == Stage.resolve, "to_resolve"),
        else_="to_mark",
    )
    counted = session.execute(select(state, func.count()).where(tables.Range.is_current).group_by(state)).all()
    return models.RangeCounts.model_validate(dict(counted))
