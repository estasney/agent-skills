from sqlalchemy import Select, func, select

from agent_skills_mcp.atlas.tables import Entity, Name, Trigram, split_trigrams


def select_exact_names(key: str) -> Select[Name]:
    """The names that equal a folded name."""
    return select(Name).join(Entity).where(Name.key == key, Entity.merged_into_id.is_(None)).order_by(Name.id)


def select_similar_names(key: str, share: float, limit: int) -> Select[Name]:
    """
    The names that have at least a share of the trigrams of a folded name, the most alike first.
    `order` finds `salesorderheader`, `customerAccount` finds `customer_account` and `statuses` finds `status`.
    The order is the similarity of PostgreSQL's pg_trgm: the trigrams in both names over the trigrams in either.
    """
    grams = split_trigrams(key)
    shared = func.count()
    return (
        select(Name)
        .join(Trigram)
        .join(Entity)
        .where(Trigram.gram.in_(grams), Entity.merged_into_id.is_(None))
        .group_by(Name.id)
        .having(shared >= share * len(grams))
        .order_by((shared * 1.0 / (len(grams) + Name.size - shared)).desc(), Name.id)
        .limit(limit)
    )
