from sqlalchemy import ColumnElement, Select, and_, case, func, literal, select, union_all
from sqlalchemy.orm import aliased

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import Script, State


def build_rejected_containers_select(producer: Script) -> Select[str]:
    """The keys of the path container claims of `producer` whose state is rejected: a person rejected them last."""
    return (
        select(orm.Mention.key)
        .join(orm.Claim, orm.Claim.id == orm.Mention.claim)
        .where(
            orm.Claim.producer_kind == producer.kind,
            orm.Claim.producer_name == producer.name,
            orm.Claim.state == State.rejected.value,
            orm.Mention.key.like(orm.Claim.kind.concat(":%")),
        )
    )


def build_missing_containers_select(project: str, producer: Script) -> Select[str, str, str, str, str | None]:
    """
    Each system, namespace or dataset on the key path of a declared thing of the project that no thing row declares,
    with its witness: the element with the smallest key, then the smallest claim id, that holds it on its key path.
    A thing whose row names a claim of `producer` is no element. A container that a claim of `producer` on the same
    witness states already, or whose claim of `producer` a person rejected, is left out. The rows are the container
    key and the witness claim: id, kind, record and state.
    """
    of_producer = and_(orm.Claim.producer_kind == producer.kind, orm.Claim.producer_name == producer.name)
    body = func.substr(orm.Thing.key, func.instr(orm.Thing.key, ":") + 1)
    element = (
        select(
            orm.Thing.key.label("key"),
            orm.Thing.kind.label("kind"),
            orm.Thing.claim.label("claim"),
            body.label("body"),
            (func.length(body) - func.length(func.replace(body, "/", ""))).label("slashes"),
        )
        .join(orm.Claim, orm.Claim.id == orm.Thing.claim)
        .where(orm.Claim.project == project, orm.Thing.kind.in_(["field", "dataset", "namespace"]), ~of_producer)
        .cte("element")
    )
    anchor = select(
        element.c.key,
        element.c.kind,
        element.c.claim,
        element.c.slashes,
        func.substr(element.c.body, 1, func.instr(element.c.body, "/") - 1).label("prefix"),
        func.substr(element.c.body, func.instr(element.c.body, "/") + 1).label("rest"),
        literal(0).label("depth"),
    ).where(func.instr(element.c.body, "/") > 0)
    prefix = anchor.cte("prefix", recursive=True)
    prefix = prefix.union_all(
        select(
            prefix.c.key,
            prefix.c.kind,
            prefix.c.claim,
            prefix.c.slashes,
            prefix.c.prefix.concat("/").concat(func.substr(prefix.c.rest, 1, func.instr(prefix.c.rest, "/") - 1)),
            func.substr(prefix.c.rest, func.instr(prefix.c.rest, "/") + 1),
            prefix.c.depth + 1,
        ).where(func.instr(prefix.c.rest, "/") > 0)
    )
    container: ColumnElement[str] = case(
        (prefix.c.depth == 0, literal("system:").concat(prefix.c.prefix)),
        (
            and_(prefix.c.kind == "field", prefix.c.depth == prefix.c.slashes - 1),
            literal("dataset:").concat(prefix.c.prefix),
        ),
        else_=literal("namespace:").concat(prefix.c.prefix),
    )
    routine_home = func.substr(orm.Thing.key, len("process:system:") + 1)
    candidates = union_all(
        select(container.label("container"), prefix.c.key, prefix.c.claim),
        select(
            literal("system:").concat(func.substr(routine_home, 1, func.instr(routine_home, "/") - 1)),
            orm.Thing.key,
            orm.Thing.claim,
        )
        .join(orm.Claim, orm.Claim.id == orm.Thing.claim)
        .where(
            orm.Claim.project == project,
            orm.Thing.kind == "process",
            orm.Thing.key.like("process:system:%/%"),
            ~of_producer,
        ),
    ).subquery("candidate")
    declared = select(orm.Thing.key).where(orm.Thing.key == candidates.c.container)
    ranked = (
        select(
            candidates.c.container,
            candidates.c.key,
            candidates.c.claim,
            func.row_number()
            .over(partition_by=candidates.c.container, order_by=(candidates.c.key, candidates.c.claim))
            .label("rank"),
        )
        .where(
            ~declared.exists(),
            candidates.c.container.not_in(build_rejected_containers_select(producer)),
        )
        .subquery("ranked")
    )
    held = aliased(orm.Claim)
    stated = (
        select(orm.RestsOn.claim)
        .join(held, held.id == orm.RestsOn.claim)
        .join(orm.Mention, orm.Mention.claim == orm.RestsOn.claim)
        .where(
            orm.RestsOn.basis == ranked.c.claim,
            orm.Mention.key == ranked.c.container,
            held.producer_kind == producer.kind,
            held.producer_name == producer.name,
        )
    )
    return (
        select(ranked.c.container, orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .join(orm.Claim, orm.Claim.id == ranked.c.claim)
        .where(ranked.c.rank == 1, ~stated.exists())
        .order_by(ranked.c.container)
    )
