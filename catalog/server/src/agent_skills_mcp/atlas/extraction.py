import time
from collections.abc import Sequence
from typing import assert_never

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from agent_skills_mcp.atlas import models, tables
from agent_skills_mcp.atlas.directives import Directive, find_places
from agent_skills_mcp.atlas.models import Stage
from agent_skills_mcp.atlas.queries.names import select_similar
from agent_skills_mcp.atlas.queries.ranges import is_current
from agent_skills_mcp.atlas.settings import Settings


def lease_next_range(session: Session, settings: Settings) -> models.Leased | models.NothingLeft:
    """Lease the first range that no agent holds. A range that waits for resolve comes before one to mark."""
    free = session.scalars(
        select(tables.Range)
        .where(is_current(), tables.Range.stage != Stage.done, tables.Range.held_until <= int(time.time()))
        .order_by(tables.Range.stage != Stage.resolve, tables.Range.file_id, tables.Range.start)
    ).first()
    match free:
        case None:
            return models.NothingLeft()
        case tables.Range() as leased:
            leased.held_until = int(time.time()) + settings.lease_seconds
            return models.Leased(
                range=leased.id,
                stage=leased.stage,
                path=leased.file.path,
                line=leased.line,
                text=leased.text,
                items=[describe_item(session, settings, item) for item in leased.undecided],
            )
        case _ as never:
            assert_never(never)


def hold_range(session: Session, settings: Settings, leased: int) -> tables.Range | models.LeaseEnded:
    """The range of a lease that has not ended, with its lease renewed."""
    held = session.get_one(tables.Range, leased)
    if held.held_until <= int(time.time()):
        return models.LeaseEnded()
    held.held_until = int(time.time()) + settings.lease_seconds
    return held


def describe_item(session: Session, settings: Settings, item: tables.Item) -> models.Item:
    similar = select_similar(item.key, settings.similarity, settings.candidate_limit)
    candidates = dict.fromkeys(name.entity for name in session.scalars(similar))
    return models.Item(
        id=item.id,
        quotes=item.quotes,
        candidates=[
            models.Candidate(id=entity.id, label=entity.label, description=entity.description) for entity in candidates
        ],
    )


def mark_names(
    session: Session, settings: Settings, leased: int, directives: Sequence[Directive]
) -> models.Marked | models.LeaseEnded:
    """Store a mention for each directive that matches one place. The reply names each directive that does not."""
    match hold_range(session, settings, leased):
        case models.LeaseEnded() as ended:
            return ended
        case tables.Range(stage=Stage.mark) as held:
            marked: dict[str, tables.Item] = {}
            unmatched: list[models.Unmatched] = []
            for directive in directives:
                match find_places(held.text, directive):
                    case [place]:
                        quote = held.text[place.start : place.stop]
                        key = tables.fold(quote)
                        marked[key] = held.items.setdefault(key, tables.Item(key=key))
                        marked[key].mentions.setdefault(
                            held.start + place.start,
                            tables.Mention(
                                start=held.start + place.start,
                                stop=held.start + place.stop,
                                line=held.line + held.text.count("\n", 0, place.start),
                                quote=quote,
                            ),
                        )
                    case places:
                        unmatched.append(models.Unmatched(directive=directive.sent, places=len(places)))
            session.flush()
            return models.Marked(
                items=[describe_item(session, settings, item) for item in marked.values()], unmatched=unmatched
            )
        case tables.Range() as held:
            raise ValueError(f"R{held.id} is at stage {held.stage}. It takes marks at stage {Stage.mark} only")
        case _ as never:
            assert_never(never)


def resolve_items(
    session: Session, settings: Settings, leased: int, decisions: Sequence[models.Decision]
) -> models.Resolved | models.LeaseEnded:
    match hold_range(session, settings, leased):
        case models.LeaseEnded() as ended:
            return ended
        case tables.Range(stage=Stage.resolve) as held:
            own = select(tables.Item).where(tables.Item.range_id == held.id)
            decided = [
                decide(session, session.scalars(own.where(tables.Item.id == decision.item)).one(), decision)
                for decision in decisions
            ]
            return models.Resolved(decided=decided, undecided=[item.id for item in held.undecided])
        case tables.Range() as held:
            raise ValueError(f"R{held.id} is at stage {held.stage}. It takes decisions at stage {Stage.resolve} only")
        case _ as never:
            assert_never(never)


def revise_items(session: Session, decisions: Sequence[models.Decision]) -> list[models.Decided]:
    finished = select(tables.Item).join(tables.Range).where(tables.Range.stage == Stage.done)
    return [
        decide(session, session.scalars(finished.where(tables.Item.id == decision.item)).one(), decision)
        for decision in decisions
    ]


def decide(session: Session, item: tables.Item, decision: models.Decision) -> models.Decided:
    """Make the item the entity of the decision. The entity gets each quote of the item as a name."""
    match decision:
        case models.Match(entity=chosen):
            entity = session.get_one(tables.Entity, chosen).target
        case models.Create(label=label, description=description):
            same = session.scalars(
                select(tables.Entity).where(tables.Entity.label == label, tables.Entity.description == description)
            ).one_or_none()
            entity = tables.Entity(label, description) if same is None else same.target
        case _ as never:
            assert_never(never)
    item.entity = entity
    for quote in item.quotes:
        entity.add_name(quote)
    session.flush()
    return models.Decided(item=item.id, entity=entity.id)


def commit_stage(session: Session, settings: Settings, leased: int) -> models.Committed | models.LeaseEnded:
    match hold_range(session, settings, leased):
        case models.LeaseEnded() as ended:
            return ended
        case tables.Range(stage=Stage.mark) as held:
            held.stage = Stage.resolve
        case tables.Range(stage=Stage.resolve, undecided=[]) as held:
            held.stage = Stage.done
        case tables.Range(stage=Stage.resolve) as held:
            waiting = ", ".join(f"M{item.id}" for item in held.undecided)
            raise ValueError(f"R{held.id} has no decision for {waiting}. Resolve them, then commit again")
        case tables.Range() as held:
            raise ValueError(f"R{held.id} is done. Call lease_range for new work")
        case _ as never:
            assert_never(never)
    return models.Committed(range=held.id, stage=held.stage)


def count_states(session: Session) -> models.Counts:
    state = case(
        (tables.Range.stage == Stage.done, "done"),
        (tables.Range.held_until > int(time.time()), "held"),
        (tables.Range.stage == Stage.resolve, "to_resolve"),
        else_="to_mark",
    )
    counted = session.execute(select(state, func.count()).where(is_current()).group_by(state)).all()
    return models.Counts.model_validate(dict(counted))
