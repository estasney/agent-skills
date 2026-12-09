import json
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass

from sqlalchemy import CTE, ColumnElement, Select, SQLColumnExpression, func, literal, select, true

from agent_skills_mcp.atlas import orm


@dataclass(frozen=True)
class RuleWalk:
    """Rule walk steps."""

    containers: Select[str, str | None]
    sources: Select[str, str]


def walk_from(keys: Sequence[str]) -> CTE:
    """Keys via json_each."""
    entry = func.json_each(json.dumps(list(keys))).table_valued("value")
    return select(entry.c.value.label("key")).cte("reached", recursive=True)


def derivation_claims(reached: CTE, joined: SQLColumnExpression[str]) -> Select[str, str, str, str | None]:
    """Id, kind, record and state of each derivation joined to a reached key."""
    return (
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .select_from(reached)
        .join(orm.Derivation, joined == reached.c.key)
        .join(orm.Claim, orm.Claim.id == orm.Derivation.claim)
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )


def upstream_select(keys: Sequence[str]) -> Select[str, str, str, str | None]:
    """Upstream derivations."""
    start = walk_from(keys)
    reached = start.union(
        select(orm.Thing.container)
        .select_from(start)
        .join(orm.Thing, orm.Thing.key == start.c.key)
        .where(orm.Thing.kind == "field"),
        select(orm.Derivation.source).select_from(start).join(orm.Derivation, orm.Derivation.target == start.c.key),
    )
    return derivation_claims(reached, orm.Derivation.target)


def trace_reach_select(datasets: Sequence[str], left_out: AbstractSet[str]) -> Select[str]:
    """
    The keys that the upstream trace from the datasets reaches: the datasets, the fields of each dataset reached,
    the dataset of each field reached, and the source of each derivation whose target is reached, but for the
    derivations of the claims of `left_out`.
    """
    start = walk_from(datasets)
    reached = start.union(
        select(orm.Thing.container)
        .select_from(start)
        .join(orm.Thing, orm.Thing.key == start.c.key)
        .where(orm.Thing.kind == "field"),
        select(orm.Thing.key)
        .select_from(start)
        .join(orm.Thing, orm.Thing.container == start.c.key)
        .where(orm.Thing.kind == "field"),
        select(orm.Derivation.source)
        .select_from(start)
        .join(orm.Derivation, orm.Derivation.target == start.c.key)
        .where(orm.Derivation.claim.not_in(sorted(left_out))),
    )
    return select(reached.c.key)


def downstream_select(keys: Sequence[str]) -> Select[str, str, str, str | None]:
    """Downstream derivations."""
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


def rule_scopes_select(
    scopes: Sequence[str], ignored_document: str | None
) -> Select[str, str, str, str, str, str | None]:
    """Scopes of rules."""
    view = orm.rule_in_scope
    return (
        select(view.c.rule, view.c.scope, orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .select_from(view)
        .join(orm.Claim, orm.Claim.id == view.c.claim)
        .where(view.c.scope.in_(scopes), citing_other_than(ignored_document))
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )


def under_path(namespace_key: str) -> ColumnElement[bool]:
    """Datasets whose key path starts with the namespace's path, at any depth."""
    prefix = f"dataset:{namespace_key.removeprefix('namespace:')}/"
    return func.substr(orm.Thing.key, 1, len(prefix)) == prefix


def under_path_select(namespace_key: str) -> Select[str]:
    return select(orm.Thing.key).where(under_path(namespace_key))


def inside_select(key: str) -> Select[str]:
    """Keys of the things inside the thing, at any depth: through containers, and for a namespace its key path."""
    seeds = (orm.Thing.key == key) | under_path(key) if key.startswith("namespace:") else orm.Thing.key == key
    start = select(orm.Thing.key).where(seeds).cte("inside", recursive=True)
    reached = start.union(select(orm.Thing.key).join(start, orm.Thing.container == start.c.key))
    return select(reached.c.key).where(reached.c.key != key)
