from collections.abc import Sequence

from sqlalchemy import Select, func, select, union_all

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import State


def mentioned_keys_select(claim_ids: Sequence[str]) -> Select[str]:
    """The keys that the claims mention."""
    return select(orm.Mention.key).distinct().where(orm.Mention.claim.in_(sorted(set(claim_ids))))


def things_select(keys: Sequence[str] | None) -> Select[str, str]:
    """Key and kind of each declared thing among the keys, or of every declared thing."""
    things = select(orm.Thing.key, orm.Thing.kind).order_by(orm.Thing.key)
    return things if keys is None else things.where(orm.Thing.key.in_(keys))


def claims_in_force_select(keys: Sequence[str] | None) -> Select[str, str]:
    """Key and record of each claim in force about the keys, or about every thing, oldest first."""
    claims = (
        select(orm.Mention.key, orm.Claim.record)
        .join(orm.Claim, orm.Claim.id == orm.Mention.claim)
        .where(orm.Claim.state.in_(State.in_force_values))
        .order_by(orm.Mention.key, orm.Claim.recorded, orm.Claim.id)
    )
    return claims if keys is None else claims.where(orm.Mention.key.in_(keys))


def storing_assets_select(concepts: Sequence[str]) -> Select[str]:
    """Datasets and fields that a meaning in force says store one of the concepts."""
    return select(orm.Meaning.asset).distinct().where(orm.Meaning.concept.in_(concepts))


def stamp_select() -> Select[int, int, int, str | None]:
    """Counts of claims, verdicts and readings, and the newest recorded time of any of them."""
    times = union_all(
        select(orm.Claim.recorded.label("recorded")),
        select(orm.Verdict.recorded),
        select(orm.Reading.recorded),
    ).subquery()
    return select(
        select(func.count()).select_from(orm.Claim).scalar_subquery(),
        select(func.count()).select_from(orm.Verdict).scalar_subquery(),
        select(func.count()).select_from(orm.Reading).scalar_subquery(),
        select(func.max(times.c.recorded)).scalar_subquery(),
    )
