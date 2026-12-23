import json
import sqlite3
from collections.abc import Sequence

from data_atlas.names import grams, normalized, spelled, words
from data_atlas.records import Closed, EntityId, worker_agent
from data_atlas.rows import rows, text
from data_atlas.settings import SearchSettings
from data_atlas.terms import TermStore
from data_atlas.vocabulary import in_scope


class Candidate(Closed):
    id: EntityId
    label: str | None
    description: str | None


class Hit(Closed):
    id: EntityId
    label: str | None
    description: str | None
    match: str


def any_of(words: list[str]) -> str:
    return " OR ".join(f'"{word}"' for word in words)


class Search:
    def __init__(self, connection: sqlite3.Connection, terms: TermStore) -> None:
        self.connection = connection
        self.terms = terms

    def findable(self, entity: str) -> bool:
        return in_scope(entity) and not rows(
            self.connection,
            "SELECT 1 FROM change WHERE entity = ? AND seq = 1 AND agent = ? "
            "AND NOT EXISTS (SELECT 1 FROM entity_mention m WHERE m.entity = change.entity)",
            entity,
            worker_agent().model_dump_json(),
        )

    def candidates(self, name: str, settings: SearchSettings) -> list[Candidate]:
        return [
            Candidate(id=entity, label=self.terms.label(entity), description=self.terms.description(entity))
            for entity in self.find_similar(name, settings)
        ]

    def exact(self, name: str) -> dict[EntityId, str]:
        found: dict[EntityId, str] = {}
        for entity, held in rows(
            self.connection,
            "SELECT entity, name FROM term_name WHERE key = ? ORDER BY CAST(substr(entity, 2) AS INTEGER)",
            normalized(name),
        ):
            if self.findable(text(entity)):
                found.setdefault(text(entity), text(held))
        return {
            entity: next(each for each in self.terms.names(entity) if normalized(each) == normalized(held))
            for entity, held in found.items()
        }

    def search(self, name: str, settings: SearchSettings) -> list[Hit]:
        found = self.exact(name) or {
            entity: next(each for each in self.terms.names(entity) if spelled(each) == key)
            for entity, key in self.find_similar(name, settings).items()
        }
        return [
            Hit(id=entity, label=self.terms.label(entity), description=self.terms.description(entity), match=match)
            for entity, match in found.items()
        ]

    def find_similar(self, name: str, settings: SearchSettings) -> dict[EntityId, str]:
        limit = settings.candidate_limit
        key, split = spelled(name), words(name)
        same = rows(
            self.connection,
            "SELECT entity, key FROM term WHERE key = ? ORDER BY CAST(substr(entity, 2) AS INTEGER)",
            key,
        )
        worded = (
            rows(
                self.connection,
                "SELECT entity, key FROM term_words WHERE term_words MATCH ? ORDER BY rank",
                any_of(split),
            )
            if split
            else []
        )
        found = self.first([*same, *worded], {}, limit)
        return (
            found
            if len(found) == limit
            else self.first([*self.containing(split), *self.similar(key, settings.trigram_threshold)], found, limit)
        )

    def containing(self, split: list[str]) -> list[tuple[str | int | None, ...]]:
        wanted = any_of([word for word in split if len(word) >= 3])
        return (
            rows(self.connection, "SELECT entity, key FROM term_grams WHERE term_grams MATCH ? ORDER BY rank", wanted)
            if wanted
            else []
        )

    def first(
        self, found: Sequence[tuple[str | int | None, ...]], earlier: dict[EntityId, str], limit: int
    ) -> dict[EntityId, str]:
        kept = {**earlier}
        for entity, key in found:
            if len(kept) == limit:
                break
            if text(entity) not in kept and self.findable(text(entity)):
                kept[text(entity)] = text(key)
        return kept

    def similar(self, key: str, threshold: float) -> list[tuple[str | int | None, ...]]:
        pieces = grams(key)
        return rows(
            self.connection,
            "WITH near AS MATERIALIZED ("
            "SELECT t.name, COUNT(*) AS shared FROM json_each(?1) g CROSS JOIN trigram t ON t.gram = g.value "
            "GROUP BY t.name HAVING CAST(COUNT(*) AS REAL) / ?2 >= ?3"
            "), scored AS ("
            "SELECT n.entity, n.key, CAST(near.shared AS REAL) / (?2 + n.size - near.shared) AS similarity "
            "FROM near JOIN trigram_name n ON n.id = near.name"
            ") SELECT entity, key FROM scored WHERE similarity >= ?3 "
            "ORDER BY similarity DESC, CAST(substr(entity, 2) AS INTEGER), key",
            json.dumps(sorted(pieces)),
            len(pieces),
            threshold,
        )
