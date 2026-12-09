"""Existing concepts that may be the same as a proposed one, under another name."""

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import Connection, Engine, select

from agent_skills_mcp.atlas import orm
from agent_skills_mcp.atlas.search import (
    ThingIndex,
    ThingKind,
    filter_kinds,
    find_substring_keys,
    list_keywords,
    read_concept_definitions,
)


@dataclass(frozen=True, slots=True)
class Proposal:
    name: str
    definition: str | None
    """None when the concept has no definition."""
    key: str | None = None
    """The concept's own key, when it is declared."""


@dataclass(frozen=True, slots=True)
class Candidate:
    key: str
    definition: str
    reason: str


@dataclass(frozen=True, slots=True)
class ProposalMatches:
    proposal: Proposal
    candidates: tuple[Candidate, ...]


@dataclass(frozen=True, slots=True)
class ConceptMatches:
    found: tuple[ProposalMatches, ...]
    by_meaning: bool
    """False when search by meaning failed or the index is missing."""


def read_declared_concepts(connection: Connection) -> list[Proposal]:
    keys = list(connection.scalars(select(orm.Thing.key).where(orm.Thing.kind == "concept").order_by(orm.Thing.key)))
    definitions = read_concept_definitions(connection, keys)
    return [Proposal(name=key.removeprefix("concept:"), definition=definitions.get(key), key=key) for key in keys]


def read_related_pairs(connection: Connection) -> set[frozenset[str]]:
    """Concept pairs that a relation in force already links, either way."""
    rows = connection.execute(select(orm.ConceptRelation.subject, orm.ConceptRelation.other))
    return {frozenset((subject, other)) for subject, other in rows}


def find_by_name(reader: Engine, name: str) -> list[tuple[str, str]]:
    """Whole name first, then each word of it."""
    texts = list(dict.fromkeys([name, *list_keywords(name)]))
    found: dict[str, str] = {}
    for text in texts:
        reason = "name" if text == name else f"name word {text!r}"
        for key in find_substring_keys(reader, text, [ThingKind.concept]):
            found.setdefault(key, reason)
    return list(found.items())


async def find_by_meaning(index: ThingIndex, proposal: Proposal, limit: int) -> list[str]:
    queries = [text for text in (proposal.name, proposal.definition) if text]
    matches = await index.search(queries, [ThingKind.concept], limit)
    return filter_kinds(matches.keys, [ThingKind.concept])


async def find_concept_matches(
    reader: Engine, index: ThingIndex | None, proposals: Sequence[Proposal] | None, limit: int
) -> ConceptMatches:
    """No proposals: each declared concept against the others, each pair once."""

    def read() -> tuple[list[Proposal], set[frozenset[str]]]:
        with reader.begin() as connection:
            return (
                read_declared_concepts(connection) if proposals is None else list(proposals),
                read_related_pairs(connection),
            )

    wanted, related = await asyncio.to_thread(read)
    by_meaning = index is not None
    seen: set[frozenset[str]] = set()
    found: list[ProposalMatches] = []
    for proposal in wanted:
        ordered = dict(await asyncio.to_thread(find_by_name, reader, proposal.name))
        if index is not None and by_meaning:
            try:
                meaning = await find_by_meaning(index, proposal, limit)
            except Exception:
                logging.getLogger(__name__).warning("Search by meaning failed.", exc_info=True)
                by_meaning = False
            else:
                for key in meaning:
                    ordered.setdefault(key, "meaning")
        kept: list[tuple[str, str]] = []
        for key, reason in ordered.items():
            pair = frozenset((proposal.key or f"proposal:{proposal.name}", key))
            if key == proposal.key or pair in related or pair in seen:
                continue
            seen.add(pair)
            kept.append((key, reason))
            if len(kept) == limit:
                break

        def read_definitions(keys: list[str]) -> dict[str, str]:
            with reader.begin() as connection:
                return read_concept_definitions(connection, keys)

        definitions = await asyncio.to_thread(read_definitions, [key for key, _ in kept])
        found.append(
            ProposalMatches(
                proposal=proposal,
                candidates=tuple(
                    Candidate(key=key, definition=definitions.get(key, ""), reason=reason) for key, reason in kept
                ),
            )
        )
    return ConceptMatches(found=tuple(found), by_meaning=by_meaning)
