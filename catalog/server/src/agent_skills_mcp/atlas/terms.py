from collections.abc import Collection, Sequence
from functools import cache

from sqlalchemy import Connection, Select, bindparam, delete, insert, select, update

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each
from agent_skills_mcp.atlas.names import normalize
from agent_skills_mcp.atlas.queries.ordering import build_number_order
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.records import Change, EntityId
from agent_skills_mcp.atlas.settling import settle_pairs


def apply_term_changes(connection: Connection, changes: Sequence[Change]) -> None:
    set_labels(connection, [each for each in changes if each.body.set_label])
    set_descriptions(connection, [each for each in changes if each.body.set_description])
    change_aliases(connection, changes)
    add_redirects(connection, changes)


def list_closing_seqs(changes: Sequence[Change]) -> list[int | None]:
    later: dict[EntityId, int] = {}
    ends: list[int | None] = []
    for change in reversed(changes):
        ends.append(later.get(change.entity))
        later[change.entity] = change.seq
    return ends[::-1]


def close_history(
    connection: Connection, table: type[orm.LabelHistory | orm.DescriptionHistory], changes: Sequence[Change]
) -> None:
    first = {each.entity: each.seq for each in reversed(changes)}
    execute_each(
        connection,
        update(table)
        .where(table.entity == bindparam("changed"), table.to_seq.is_(None))
        .values(to_seq=bindparam("seq")),
        [{"changed": entity, "seq": seq} for entity, seq in first.items()],
    )


def set_labels(connection: Connection, changes: Sequence[Change]) -> None:
    last = {each.entity: each.body.label for each in changes}
    connection.execute(
        delete(orm.Label).where(orm.Label.entity.in_(build_set("entities", str))), {"entities": list(last)}
    )
    execute_each(
        connection,
        insert(orm.Label),
        [{"entity": entity, "label": label} for entity, label in last.items() if label is not None],
    )
    close_history(connection, orm.LabelHistory, changes)
    execute_each(
        connection,
        insert(orm.LabelHistory),
        [
            {"entity": each.entity, "label": each.body.label, "from_seq": each.seq, "to_seq": end}
            for each, end in zip(changes, list_closing_seqs(changes), strict=True)
        ],
    )


def set_descriptions(connection: Connection, changes: Sequence[Change]) -> None:
    last = {each.entity: each.body.description for each in changes}
    connection.execute(
        delete(orm.Description).where(orm.Description.entity.in_(build_set("entities", str))),
        {"entities": list(last)},
    )
    execute_each(
        connection,
        insert(orm.Description),
        [
            {"entity": entity, "description": description, "key": normalize(description)}
            for entity, description in last.items()
            if description is not None
        ],
    )
    close_history(connection, orm.DescriptionHistory, changes)
    execute_each(
        connection,
        insert(orm.DescriptionHistory),
        [
            {"entity": each.entity, "description": each.body.description, "from_seq": each.seq, "to_seq": end}
            for each, end in zip(changes, list_closing_seqs(changes), strict=True)
        ],
    )


def change_aliases(connection: Connection, changes: Sequence[Change]) -> None:
    removed, added = settle_pairs(
        [
            ((change.entity, alias), is_added)
            for change in changes
            for is_added, aliases in ((False, change.body.aliases_removed), (True, change.body.aliases_added))
            for alias in aliases
        ]
    )
    execute_each(
        connection,
        delete(orm.Alias).where(orm.Alias.entity == bindparam("holder"), orm.Alias.alias == bindparam("removed")),
        [{"holder": entity, "removed": alias} for entity, alias in removed],
    )
    execute_each(
        connection,
        insert(orm.Alias),
        [{"entity": entity, "alias": alias} for entity, alias in added],
    )


def add_redirects(connection: Connection, changes: Sequence[Change]) -> None:
    execute_each(
        connection,
        insert(orm.Redirect),
        [{"entity": each.entity, "target": each.body.redirect} for each in changes if each.body.redirect is not None],
    )


def list_names(connection: Connection, entities: Collection[EntityId]) -> dict[EntityId, list[str]]:
    labels = read_labels(connection, entities)
    return {
        entity: [*([labels[entity]] if entity in labels else []), *aliases]
        for entity, aliases in list_aliases(connection, entities).items()
    }


def list_descriptions(connection: Connection, entities: Collection[EntityId]) -> dict[EntityId, list[str]]:
    held: dict[EntityId, dict[str, None]] = {entity: {} for entity in entities}
    for entity, found in connection.execute(
        select(orm.DescriptionHistory.entity, orm.DescriptionHistory.description)
        .where(orm.DescriptionHistory.entity.in_(build_set("entities", str)))
        .order_by(orm.DescriptionHistory.from_seq),
        {"entities": list(entities)},
    ):
        if found is not None:
            held[entity][found] = None
    return {entity: list(found) for entity, found in held.items()}


@cache
def build_labels_select() -> Select[str, str]:
    return select(orm.Label.entity, orm.Label.label).where(orm.Label.entity.in_(build_set("entities", str)))


def read_labels(connection: Connection, entities: Collection[EntityId]) -> dict[EntityId, str]:
    return dict(connection.execute(build_labels_select(), {"entities": list(entities)}).all())


@cache
def build_descriptions_select() -> Select[str, str]:
    return select(orm.Description.entity, orm.Description.description).where(
        orm.Description.entity.in_(build_set("entities", str))
    )


def read_descriptions(connection: Connection, entities: Collection[EntityId]) -> dict[EntityId, str]:
    return dict(connection.execute(build_descriptions_select(), {"entities": list(entities)}).all())


@cache
def build_aliases_select() -> Select[str, str]:
    return (
        select(orm.Alias.entity, orm.Alias.alias)
        .where(orm.Alias.entity.in_(build_set("entities", str)))
        .order_by(orm.Alias.alias)
    )


def list_aliases(connection: Connection, entities: Collection[EntityId]) -> dict[EntityId, list[str]]:
    held: dict[EntityId, list[str]] = {entity: [] for entity in entities}
    for entity, alias in connection.execute(build_aliases_select(), {"entities": list(entities)}):
        held[entity].append(alias)
    return held


def list_redirects(connection: Connection) -> list[tuple[EntityId, EntityId]]:
    return list(
        connection.execute(
            select(orm.Redirect.entity, orm.Redirect.target).order_by(build_number_order(orm.Redirect.entity))
        )
    )


@cache
def build_targets_select() -> Select[str, str]:
    return select(orm.Redirect.entity, orm.Redirect.target).where(orm.Redirect.entity.in_(build_set("entities", str)))


def follow_redirects(connection: Connection, entities: Collection[EntityId]) -> dict[EntityId, EntityId]:
    chains = {entity: [entity] for entity in entities}
    asked = set(chains)
    while asked:
        found = dict(connection.execute(build_targets_select(), {"entities": list(asked)}).all())
        asked.clear()
        for chain in chains.values():
            match found.get(chain[-1]):
                case str(target) if target not in chain:
                    chain.append(target)
                    asked.add(target)
                case _:
                    pass
    return {entity: chain[-1] for entity, chain in chains.items()}
