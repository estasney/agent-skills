import re
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime

from sqlalchemy import Connection, insert, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.db import execute_each, return_each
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
    execute_each(
        connection,
        insert(orm.Change),
        [{"entity": entity, "agent": agent, "at": now.isoformat(), "body": each} for each, entity in made.items()],
    )
    return made


def add_names(connection: Connection, agent: Agent, names: Mapping[int, Collection[str]], now: datetime) -> None:
    held = {
        (entity, name)
        for entity, name in connection.execute(
            select(orm.Name.entity, orm.Name.name).where(orm.Name.entity.in_(build_set("entities", int))),
            {"entities": list(names)},
        )
    }
    new = {
        entity: found
        for entity, sent in names.items()
        if (found := [name for name in dict.fromkeys(sent) if (entity, name) not in held])
    }
    store_names(connection, [(entity, name) for entity, found in new.items() for name in found])
    execute_each(
        connection,
        insert(orm.Change),
        [
            {"entity": entity, "agent": agent, "at": now.isoformat(), "body": Named(names=found)}
            for entity, found in new.items()
        ],
    )


def store_names(connection: Connection, names: Sequence[tuple[int, str]]) -> None:
    grams = {name: split_trigrams(normalize_words(name)) for _, name in names}
    stored = return_each(
        connection,
        insert(orm.Name).returning(orm.Name.id, orm.Name.name),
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
        [{"gram": gram, "name": number} for number, name in stored for gram in grams[name]],
    )


def find_same_terms(connection: Connection, terms: Collection[Created]) -> dict[Created, list[int]]:
    held: dict[tuple[str, str], list[int]] = {}
    for entity, label, description in connection.execute(
        select(orm.Entity.id, orm.Entity.label_key, orm.Entity.description_key)
        .where(
            orm.Entity.label_key.in_(build_set("labels", str)),
            orm.Entity.description_key.in_(build_set("descriptions", str)),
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
