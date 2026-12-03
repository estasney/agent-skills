"""Recursive walks over the index: from things to where their data comes from, or to what is derived from them."""

import json
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import CTE, ColumnElement, Select, SQLColumnExpression, func, literal, select, true

from agent_skills_mcp.atlas import orm


@dataclass(frozen=True)
class RuleWalk:
    """
    The steps from a thing to everything whose rules can reach it. `containers` selects each reached thing that
    is declared, with its container or None. `sources` selects pairs of a reached target and a source of a
    derivation.
    """

    containers: Select[str, str | None]
    sources: Select[str, str]


def walk_from(keys: Sequence[str]) -> CTE:
    """
    The start of a recursive walk: the keys as rows of the column `key`. `json_each` takes the list as one bound
    value, so a list of any length fits.
    """
    entry = func.json_each(json.dumps(list(keys))).table_valued("value")
    return select(entry.c.value.label("key")).cte("reached", recursive=True)


def derivation_claims(reached: CTE, joined: SQLColumnExpression[str]) -> Select[str, str | None]:
    """The record and state of each derivation whose `joined` column holds a reached key."""
    return (
        select(orm.Claim.record, orm.Claim.state)
        .select_from(reached)
        .join(orm.Derivation, joined == reached.c.key)
        .join(orm.Claim, orm.Claim.id == orm.Derivation.claim)
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )


def upstream_select(keys: Sequence[str]) -> Select[str, str | None]:
    """
    Every derivation on a path from the things to where their data comes from. A field also follows the
    derivations of its dataset.
    """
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
    """Every derivation on a path from the things to what is derived from them. A dataset includes its fields."""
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
    """True for a claim that does not cite `ignored_document`. A report cites no document."""
    if ignored_document is None:
        return true()
    return orm.Claim.document.is_distinct_from(ignored_document)


def rule_walk(key: str, ignored_document: str | None) -> RuleWalk:
    """Derivations whose claims cite `ignored_document` are not followed."""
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
    """The rule, scope, claim record and claim state of each rule scope on one of `scopes`."""
    view = orm.rule_in_scope
    return (
        select(view.c.rule, view.c.scope, orm.Claim.record, orm.Claim.state)
        .select_from(view)
        .join(orm.Claim, orm.Claim.id == view.c.claim)
        .where(view.c.scope.in_(scopes), citing_other_than(ignored_document))
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )
