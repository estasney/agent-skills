"""Recursive lineage walks over the index."""

import json
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import CTE, ColumnElement, Select, SQLColumnExpression, func, literal, select, true

from agent_skills_mcp.atlas import orm


@dataclass(frozen=True)
class RuleWalk:
    """Steps from a thing to whatever rules can reach it from."""

    containers: Select[str, str | None]
    sources: Select[str, str]


def walk_from(keys: Sequence[str]) -> CTE:
    """Walk start: keys via `json_each` on one bound list."""
    entry = func.json_each(json.dumps(list(keys))).table_valued("value")
    return select(entry.c.value.label("key")).cte("reached", recursive=True)


def derivation_claims(reached: CTE, joined: SQLColumnExpression[str]) -> Select[str, str | None]:
    """Record and state of each derivation joined to a reached key."""
    return (
        select(orm.Claim.record, orm.Claim.state)
        .select_from(reached)
        .join(orm.Derivation, joined == reached.c.key)
        .join(orm.Claim, orm.Claim.id == orm.Derivation.claim)
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )


def upstream_select(keys: Sequence[str]) -> Select[str, str | None]:
    """Derivations upstream. A field also follows its dataset."""
    start = walk_from(keys)
    reached = start.union(
        select(orm.Thing.container)
        .select_from(start)
        .join(orm.Thing, orm.Thing.key == start.c.key)
        .where(orm.Thing.kind == "field"),
        select(orm.Derivation.source).select_from(start).join(orm.Derivation, orm.Derivation.target == start.c.key),
    )
    return derivation_claims(reached, orm.Derivation.target)


def downstream_select(keys: Sequence[str]) -> Select[str, str | None]:
    """Derivations downstream. A dataset includes its fields."""
    start = walk_from(keys)
    reached = start.union(
        select(orm.Thing.key)
        .select_from(start)
        .join(orm.Thing, orm.Thing.container == start.c.key)
        .where(orm.Thing.kind == "field"),
        select(orm.Derivation.target).select_from(start).join(orm.Derivation, orm.Derivation.source == start.c.key),
    )
    return derivation_claims(reached, orm.Derivation.source)


def citing_other_than(ignored_document: str | None) -> ColumnElement[bool]:
    """Not citing `ignored_document`."""
    if ignored_document is None:
        return true()
    return orm.Claim.document.is_distinct_from(ignored_document)


def rule_walk(key: str, ignored_document: str | None) -> RuleWalk:
    """Skips derivations citing `ignored_document`."""
    counted = (
        select(orm.Derivation.target, orm.Derivation.source)
        .join(orm.Claim, orm.Claim.id == orm.Derivation.claim)
        .where(citing_other_than(ignored_document))
    )
    counted_steps = counted.cte("counted")
    start = select(literal(key).label("key")).cte("reached", recursive=True)
    reached = start.union(
        select(orm.Thing.container)
        .select_from(start)
        .join(orm.Thing, orm.Thing.key == start.c.key)
        .where(orm.Thing.container.is_not(None)),
        select(counted_steps.c.source).select_from(start).join(counted_steps, counted_steps.c.target == start.c.key),
    )
    return RuleWalk(
        containers=select(orm.Thing.key, orm.Thing.container).join(reached, reached.c.key == orm.Thing.key),
        sources=counted.join(reached, reached.c.key == orm.Derivation.target)
        .distinct()
        .order_by(orm.Derivation.target, orm.Derivation.source),
    )


def rule_scopes_select(scopes: Sequence[str], ignored_document: str | None) -> Select[str, str, str, str | None]:
    """Rule scopes on `scopes`, with claim record and state."""
    view = orm.rule_in_scope
    return (
        select(view.c.rule, view.c.scope, orm.Claim.record, orm.Claim.state)
        .select_from(view)
        .join(orm.Claim, orm.Claim.id == view.c.claim)
        .where(view.c.scope.in_(scopes), citing_other_than(ignored_document))
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )
