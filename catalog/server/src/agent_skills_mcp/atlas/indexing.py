from collections.abc import Sequence

from sqlalchemy import Connection, bindparam, delete, insert, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each, read_next_number
from agent_skills_mcp.atlas.names import normalize, normalize_words, split_trigrams
from agent_skills_mcp.atlas.queries.sets import build_set
from agent_skills_mcp.atlas.records import Change, EntityId
from agent_skills_mcp.atlas.terms import list_names


def list_renamed(changes: Sequence[Change]) -> list[EntityId]:
    latest_first = dict.fromkeys(
        each.entity
        for each in reversed(changes)
        if each.body.set_label or each.body.aliases_added or each.body.aliases_removed
    )
    return list(latest_first)[::-1]


def apply_index_changes(connection: Connection, changes: Sequence[Change]) -> None:
    renamed = list_renamed(changes)
    remove_from_index(connection, renamed)
    add_to_index(connection, renamed)


def remove_from_index(connection: Connection, entities: list[EntityId]) -> None:
    held = connection.execute(
        select(orm.TrigramName.id, orm.TrigramName.key).where(orm.TrigramName.entity.in_(build_set("entities", str))),
        {"entities": entities},
    ).all()
    if not held:
        return
    execute_each(
        connection,
        delete(orm.Trigram).where(orm.Trigram.gram == bindparam("piece"), orm.Trigram.name == bindparam("number")),
        [{"piece": piece, "number": number} for number, key in held for piece in split_trigrams(key)],
    )
    for table in (orm.Term, orm.TermName, orm.TermWords, orm.TermGrams, orm.TrigramName):
        connection.execute(delete(table).where(table.entity.in_(build_set("entities", str))), {"entities": entities})


def add_to_index(connection: Connection, entities: list[EntityId]) -> None:
    names = list_names(connection, entities)
    keys = [
        (entity, key)
        for entity in entities
        for key in sorted({normalize_words(name) for name in names[entity] if normalize_words(name)})
    ]
    for table in (orm.Term, orm.TermWords, orm.TermGrams):
        execute_each(connection, insert(table), [{"entity": entity, "key": key} for entity, key in keys])
    execute_each(
        connection,
        insert(orm.TermName).prefix_with("OR IGNORE"),
        [
            {"entity": entity, "name": name, "key": key}
            for entity in entities
            for name in names[entity]
            if (key := normalize(name))
        ],
    )
    pieces = [
        (number, entity, key, split_trigrams(key))
        for number, (entity, key) in enumerate(keys, read_next_number(connection, orm.TrigramName.id))
    ]
    execute_each(
        connection,
        insert(orm.TrigramName),
        [{"id": number, "entity": entity, "key": key, "size": len(grams)} for number, entity, key, grams in pieces],
    )
    execute_each(
        connection,
        insert(orm.Trigram),
        [{"gram": gram, "name": number} for number, _, _, grams in pieces for gram in grams],
    )
