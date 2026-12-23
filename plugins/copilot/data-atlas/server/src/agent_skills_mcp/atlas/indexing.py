from sqlalchemy import Connection, bindparam, delete, insert, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each
from agent_skills_mcp.atlas.names import normalize, normalize_words, split_trigrams
from agent_skills_mcp.atlas.records import Change
from agent_skills_mcp.atlas.terms import list_names


def apply_index_change(connection: Connection, change: Change) -> None:
    body = change.body
    if body.set_label or body.aliases_added or body.aliases_removed:
        remove_from_index(connection, change.entity)
        add_to_index(connection, change.entity)


def remove_from_index(connection: Connection, entity: str) -> None:
    held = connection.execute(
        select(orm.TrigramName.id, orm.TrigramName.key).where(orm.TrigramName.entity == entity)
    ).all()
    if not held:
        return
    execute_each(
        connection,
        delete(orm.Trigram).where(orm.Trigram.gram == bindparam("piece"), orm.Trigram.name == bindparam("number")),
        [{"piece": piece, "number": number} for number, key in held for piece in split_trigrams(key)],
    )
    for table in (orm.Term, orm.TermName, orm.TermWords, orm.TermGrams, orm.TrigramName):
        connection.execute(delete(table).where(table.entity == entity))


def add_to_index(connection: Connection, entity: str) -> None:
    names = list_names(connection, entity)
    keys = sorted({normalize_words(name) for name in names if normalize_words(name)})
    for table in (orm.Term, orm.TermWords, orm.TermGrams):
        execute_each(connection, insert(table), [{"entity": entity, "key": key} for key in keys])
    execute_each(
        connection,
        insert(orm.TermName).prefix_with("OR IGNORE"),
        [{"entity": entity, "name": name, "key": key} for name in names if (key := normalize(name))],
    )
    for key in keys:
        pieces = split_trigrams(key)
        number = connection.execute(
            insert(orm.TrigramName).returning(orm.TrigramName.id), {"entity": entity, "key": key, "size": len(pieces)}
        ).scalar_one()
        execute_each(connection, insert(orm.Trigram), [{"gram": gram, "name": number} for gram in pieces])
