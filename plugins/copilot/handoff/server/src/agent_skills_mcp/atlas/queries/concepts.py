from collections.abc import Sequence

from sqlalchemy import Select, func, or_, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import State
from agent_skills_mcp.atlas.statements import Missing


def field_data_types_select(keys: Sequence[str]) -> Select[str, str | None]:
    """Key and data type of each field declaration in force, as contents_of reads them."""
    return (
        select(orm.Thing.key, func.json_extract(orm.Claim.record, "$.statement.data_type"))
        .select_from(orm.Thing)
        .join(orm.Mention, orm.Mention.key == orm.Thing.key)
        .join(
            orm.Claim,
            (orm.Claim.id == orm.Mention.claim)
            & (orm.Claim.kind == orm.Thing.kind)
            & orm.Claim.state.in_(State.in_force_values),
        )
        .where(orm.Thing.key.in_(keys), orm.Thing.kind == "field")
        .order_by(orm.Thing.key, orm.Claim.recorded, orm.Claim.id)
    )


def asset_counts_select(concepts: Sequence[str]) -> Select[str, int]:
    """Assets that store each concept, by any match."""
    return (
        select(orm.Meaning.concept, func.count(orm.Meaning.asset.distinct()))
        .where(orm.Meaning.concept.in_(concepts))
        .group_by(orm.Meaning.concept)
    )


def relationships_between_select(datasets: Sequence[str]) -> Select[str, str | None]:
    """Relationships whose two sides are both among the datasets."""
    return (
        select(orm.Claim.record, orm.Claim.state)
        .join(orm.Relationship, orm.Relationship.claim == orm.Claim.id)
        .where(orm.Relationship.left_dataset.in_(datasets), orm.Relationship.right_dataset.in_(datasets))
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )


def meaning_gaps_select(datasets: Sequence[str]) -> Select[str, str | None]:
    """Gaps of meaning on the datasets or their fields."""
    fields = select(orm.Thing.key).where(orm.Thing.container.in_(datasets), orm.Thing.kind == "field")
    return (
        select(orm.Claim.record, orm.Claim.state)
        .join(orm.Gap, orm.Gap.claim == orm.Claim.id)
        .where(orm.Gap.missing == Missing.meaning, or_(orm.Gap.subject.in_(datasets), orm.Gap.subject.in_(fields)))
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )
