from collections.abc import Sequence

from sqlalchemy import Select, func, or_, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.claims import State
from agent_skills_mcp.atlas.statements import Missing


def build_field_declarations_select(keys: Sequence[str]) -> Select[str, str, str, str, str | None]:
    """The declarations of the fields that are not rejected, with their ids, kinds, records and states."""
    return (
        select(orm.Thing.key, orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .select_from(orm.Thing)
        .join(orm.Mention, orm.Mention.key == orm.Thing.key)
        .join(
            orm.Claim,
            (orm.Claim.id == orm.Mention.claim)
            & (orm.Claim.kind == orm.Thing.kind)
            & (orm.Claim.state != State.rejected.value),
        )
        .where(orm.Thing.key.in_(keys), orm.Thing.kind == "field")
        .order_by(orm.Thing.key, orm.Claim.id)
    )


def build_asset_counts_select(concepts: Sequence[str]) -> Select[str, int]:
    """Assets that store each concept, by any match."""
    return (
        select(orm.Meaning.concept, func.count(orm.Meaning.asset.distinct()))
        .where(orm.Meaning.concept.in_(concepts))
        .group_by(orm.Meaning.concept)
    )


def build_joins_between_select(datasets: Sequence[str]) -> Select[str, str, str, str | None]:
    """The relationship claims and the foreign key claims whose two datasets are both among `datasets`."""
    relationships = select(orm.Relationship.claim).where(
        orm.Relationship.left_dataset.in_(datasets), orm.Relationship.right_dataset.in_(datasets)
    )
    foreign_keys = select(orm.ForeignKeyPair.claim).where(
        orm.ForeignKeyPair.dataset.in_(datasets), orm.ForeignKeyPair.referenced_dataset.in_(datasets)
    )
    return (
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .where(or_(orm.Claim.id.in_(relationships), orm.Claim.id.in_(foreign_keys)))
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )


def build_meaning_gaps_select(datasets: Sequence[str]) -> Select[str, str, str, str | None]:
    fields = select(orm.Thing.key).where(orm.Thing.container.in_(datasets), orm.Thing.kind == "field")
    return (
        select(orm.Claim.id, orm.Claim.kind, orm.Claim.record, orm.Claim.state)
        .join(orm.Gap, orm.Gap.claim == orm.Claim.id)
        .where(orm.Gap.missing == Missing.meaning, or_(orm.Gap.subject.in_(datasets), orm.Gap.subject.in_(fields)))
        .order_by(orm.Claim.recorded, orm.Claim.id)
    )


def build_category_parents_select() -> Select[str, str | None]:
    """Each category, with the parent that one of its declarations in force gives, or null."""
    return select(orm.Category.category, orm.Category.parent)


def build_stated_glossaries_select(concepts: Sequence[str]) -> Select[str, str]:
    """The glossaries that the glossary statements in force give each concept."""
    return select(orm.ConceptGlossary.concept, orm.ConceptGlossary.glossary).where(
        orm.ConceptGlossary.concept.in_(concepts)
    )


def build_home_glossaries_select(concepts: Sequence[str]) -> Select[str, str]:
    """The default glossary of the project of each declaration in force of each concept."""
    return (
        select(orm.Mention.key, orm.DefaultGlossary.glossary)
        .distinct()
        .select_from(orm.Mention)
        .join(orm.Claim, orm.Claim.id == orm.Mention.claim)
        .join(orm.DefaultGlossary, orm.DefaultGlossary.project == orm.Claim.project)
        .where(
            orm.Mention.key.in_(concepts),
            orm.Claim.kind == "concept",
            orm.Claim.state.in_(State.in_force_values),
        )
    )
