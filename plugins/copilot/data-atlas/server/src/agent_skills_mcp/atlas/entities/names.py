import re
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime

from sqlalchemy import Connection, func, insert, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.database.engine import execute_each, return_each
from agent_skills_mcp.atlas.entities.history import append_changes
from agent_skills_mcp.atlas.models.changes import Agent, Created, Named
from agent_skills_mcp.atlas.queries.sets import build_set


def normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def is_word_start(previous: str, current: str, following: str) -> bool:
    return current.isupper() and (
        previous.islower() or previous.isdigit() or (previous.isupper() and following.islower())
    )


def split_words(name: str) -> list[str]:
    parts: list[str] = []
    for run in re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", name)):
        cuts = [
            index
            for index in range(1, len(run))
            if is_word_start(run[index - 1], run[index], run[index + 1 : index + 2])
        ]
        parts += [run[start:end] for start, end in zip([0, *cuts], [*cuts, len(run)], strict=True)]
    return [found for part in parts if (found := normalize(part))]


def normalize_words(name: str) -> str:
    return " ".join(split_words(name)) or normalize(name)


def split_trigrams(key: str) -> set[str]:
    padded = [f"  {word} " for word in re.findall(r"[^\W_]+", key)]
    return {word[at : at + 3] for word in padded for at in range(len(word) - 2)}


def create_entities(
    connection: Connection, agent: Agent, terms: Sequence[Created], now: datetime
) -> dict[Created, int]:
    made = {
        Created(label=label, description=description): entity
        for entity, label, description in return_each(
            connection,
            insert(orm.Entity).returning(orm.Entity.id, orm.Entity.label, orm.Entity.description),
            [
                {
                    "label": each.label,
                    "description": each.description,
                    "label_key": normalize(each.label),
                    "description_key": normalize(each.description),
                    "merged_into": None,
                }
                for each in terms
            ],
        )
    }
    store_names(connection, [(entity, each.label) for each, entity in made.items()])
    append_changes(connection, agent, now, [(entity, each) for each, entity in made.items()])
    return made


def add_names(connection: Connection, agent: Agent, names: Mapping[int, Collection[str]], now: datetime) -> None:
    new: dict[int, list[str]] = {}
    for entity, name in store_names(connection, [(entity, name) for entity, sent in names.items() for name in sent]):
        new.setdefault(entity, []).append(name)
    append_changes(connection, agent, now, [(entity, Named(names=sorted(found))) for entity, found in new.items()])


def store_names(connection: Connection, names: Sequence[tuple[int, str]]) -> list[tuple[int, str]]:
    grams = {name: split_trigrams(normalize_words(name)) for _, name in names}
    stored = return_each(
        connection,
        insert(orm.Name).prefix_with("OR IGNORE").returning(orm.Name.id, orm.Name.entity, orm.Name.name),
        [
            {
                "entity": entity,
                "name": name,
                "key": normalize(name),
                "words": normalize_words(name),
                "size": len(grams[name]),
            }
            for entity, name in names
        ],
    )
    execute_each(
        connection,
        insert(orm.Trigram),
        [{"gram": gram, "name": number} for number, _, name in stored for gram in grams[name]],
    )
    return [(entity, name) for _, entity, name in stored]


def find_same_terms(connection: Connection, terms: Collection[Created]) -> dict[Created, list[int]]:
    held: dict[tuple[str, str], list[int]] = {}
    for entity, label, description in connection.execute(
        select(orm.Entity.id, orm.Entity.label_key, orm.Entity.description_key)
        .where(
            orm.Entity.label_key.in_(build_set("labels", list[str])),
            orm.Entity.description_key.in_(build_set("descriptions", list[str])),
            orm.Entity.merged_into.is_(None),
        )
        .order_by(orm.Entity.id),
        {
            "labels": list({normalize(each.label) for each in terms}),
            "descriptions": list({normalize(each.description) for each in terms}),
        },
    ):
        held.setdefault((label, description), []).append(entity)
    return {each: same for each in terms if (same := held.get((normalize(each.label), normalize(each.description))))}


def find_targets(connection: Connection, entities: Collection[int]) -> dict[int, int]:
    return dict(
        connection.execute(
            select(orm.Entity.id, func.coalesce(orm.Entity.merged_into, orm.Entity.id)).where(
                orm.Entity.id.in_(build_set("entities", list[int]))
            ),
            {"entities": list(entities)},
        ).all()
    )
