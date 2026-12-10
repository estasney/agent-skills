"""The record of a build: the window of time whose claims the report of a build counts as its own."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import assert_never

from sqlalchemy import ColumnElement, Connection, SQLColumnExpression, exists, func, insert, select, true

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import Found, Inference, InferenceMethod, State
from agent_skills_mcp.atlas.index import read_found
from agent_skills_mcp.atlas.queries.writes import utc_text
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import ConceptRelation, ConceptRelationKind


@dataclass(frozen=True)
class BuildWindow:
    """The time after `since` up to `until`. `since` is None for the first build of a project."""

    since: datetime | None
    until: datetime


@dataclass(frozen=True)
class SamePair:
    """Two concepts that the matcher judged the same."""

    subject: str
    other: str


@dataclass(frozen=True)
class BuildFacts:
    """What the window of a build shows."""

    window: BuildWindow
    recorded: int
    """The claims of the project recorded in the window."""
    left_force: int
    """The claims of the project recorded before the window that are stale or rejected now."""
    new_concepts: tuple[str, ...]
    """The declared concepts whose first claim was recorded in the window, by key."""
    same_pairs: tuple[SamePair, ...]
    """The pairs that the matcher judged the same in the window, in the order of their claims."""


def window_of_call(latest: BuildWindow | None, now: datetime, *, changed: bool) -> BuildWindow:
    """
    The window of a report at `now`: a new window from the end of the latest one when the store holds no build of
    the project, or when a claim or a verdict of the project was recorded after the latest window. Else the latest.
    """
    match latest:
        case None:
            return BuildWindow(None, now)
        case BuildWindow(until=until) if changed:
            return BuildWindow(until, now)
        case BuildWindow():
            return latest
        case _:
            assert_never(latest)


def same_pairs_of(found: Iterable[Found]) -> list[SamePair]:
    """The claims that state a same-as concept relation by a judgment of the matcher, each as its pair."""
    pairs: list[SamePair] = []
    for item in found:
        match item.claim.statement, item.claim.evidence:
            case (
                ConceptRelation(subject=subject, relation=ConceptRelationKind.same_as, other=other),
                Inference(method=InferenceMethod.concept_match),
            ):
                pairs.append(SamePair(key_of(subject), key_of(other)))
            case _:
                continue
    return pairs


def read_latest_build(connection: Connection, project: str) -> BuildWindow | None:
    row = connection.execute(
        select(orm.Build.since, orm.Build.until)
        .where(orm.Build.project == project)
        .order_by(orm.Build.id.desc())
        .limit(1)
    ).one_or_none()
    if row is None:
        return None
    since, until = row
    return BuildWindow(None if since is None else datetime.fromisoformat(since), datetime.fromisoformat(until))


def recorded_after(connection: Connection, project: str, moment: datetime) -> bool:
    """A claim of the project, or a verdict on a claim of the project, was recorded after the moment."""
    after = utc_text(moment)
    claims = select(orm.Claim.id).where(orm.Claim.project == project, orm.Claim.recorded > after)
    verdicts = (
        select(orm.Verdict.id)
        .join(orm.Claim, orm.Claim.id == orm.Verdict.claim)
        .where(orm.Claim.project == project, orm.Verdict.recorded > after)
    )
    return connection.execute(select(exists(claims) | exists(verdicts))).scalar_one()


def write_build(connection: Connection, project: str, window: BuildWindow) -> None:
    connection.execute(
        insert(orm.Build).values(
            project=project,
            since=None if window.since is None else utc_text(window.since),
            until=utc_text(window.until),
        )
    )


def after_since(column: SQLColumnExpression[str], window: BuildWindow) -> ColumnElement[bool]:
    return true() if window.since is None else column > utc_text(window.since)


def read_build_facts(connection: Connection, project: str, window: BuildWindow) -> BuildFacts:
    until = utc_text(window.until)
    in_window = (orm.Claim.project == project) & after_since(orm.Claim.recorded, window) & (orm.Claim.recorded <= until)
    left_force = (
        0
        if window.since is None
        else connection.execute(
            select(func.count()).where(
                orm.Claim.project == project,
                orm.Claim.recorded <= utc_text(window.since),
                orm.Claim.state.in_((State.stale.value, State.rejected.value)),
            )
        ).scalar_one()
    )
    first_claims = (
        select(orm.Thing.key, func.min(orm.Claim.recorded).label("first"))
        .join(orm.Mention, orm.Mention.key == orm.Thing.key)
        .join(orm.Claim, orm.Claim.id == orm.Mention.claim)
        .where(orm.Thing.kind == "concept")
        .group_by(orm.Thing.key)
        .subquery()
    )
    concepts = connection.scalars(
        select(first_claims.c.key)
        .where(after_since(first_claims.c.first, window), first_claims.c.first <= until)
        .order_by(first_claims.c.key)
    )
    relations = read_found(
        connection.execute(
            select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
            .where(in_window, orm.Claim.kind == "concept_relation", orm.Claim.state != State.rejected.value)
            .order_by(orm.Claim.recorded, orm.Claim.id)
        )
    )
    return BuildFacts(
        window=window,
        recorded=connection.execute(select(func.count()).where(in_window)).scalar_one(),
        left_force=left_force,
        new_concepts=tuple(concepts),
        same_pairs=tuple(same_pairs_of(relations)),
    )
