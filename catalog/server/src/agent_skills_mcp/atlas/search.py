import json
import sqlite3
from collections.abc import Sequence

from agent_skills_mcp.atlas.names import normalize, normalize_words, split_trigrams, split_words
from agent_skills_mcp.atlas.records import Closed, EntityId, build_worker_agent
from agent_skills_mcp.atlas.rows import fetch_rows, require_text
from agent_skills_mcp.atlas.settings import SearchSettings
from agent_skills_mcp.atlas.terms import TermStore
from agent_skills_mcp.atlas.vocabulary import is_in_scope


class Candidate(Closed):
    id: EntityId
    label: str | None
    description: str | None


class Hit(Closed):
    id: EntityId
    label: str | None
    description: str | None
    match: str


def build_any_query(words: list[str]) -> str:
    return " OR ".join(f'"{word}"' for word in words)


class Search:
    def __init__(self, connection: sqlite3.Connection, terms: TermStore) -> None:
        self.connection = connection
        self.terms = terms

    def is_findable(self, entity: str) -> bool:
        return is_in_scope(entity) and not fetch_rows(
            self.connection,
            "SELECT 1 FROM change WHERE entity = ? AND seq = 1 AND agent = ? "
            "AND NOT EXISTS (SELECT 1 FROM entity_mention m WHERE m.entity = change.entity)",
            entity,
            build_worker_agent().model_dump_json(),
        )

    def find_candidates(self, name: str, settings: SearchSettings) -> list[Candidate]:
        return [
            Candidate(id=entity, label=self.terms.read_label(entity), description=self.terms.read_description(entity))
            for entity in self.find_similar(name, settings)
        ]

    def find_exact(self, name: str) -> dict[EntityId, str]:
        found: dict[EntityId, str] = {}
        for entity, held in fetch_rows(
            self.connection,
            "SELECT entity, name FROM term_name WHERE key = ? ORDER BY CAST(substr(entity, 2) AS INTEGER)",
            normalize(name),
        ):
            if self.is_findable(require_text(entity)):
                found.setdefault(require_text(entity), require_text(held))
        return {
            entity: next(each for each in self.terms.list_names(entity) if normalize(each) == normalize(held))
            for entity, held in found.items()
        }

    def search(self, name: str, settings: SearchSettings) -> list[Hit]:
        found = self.find_exact(name) or {
            entity: next(each for each in self.terms.list_names(entity) if normalize_words(each) == key)
            for entity, key in self.find_similar(name, settings).items()
        }
        return [
            Hit(
                id=entity,
                label=self.terms.read_label(entity),
                description=self.terms.read_description(entity),
                match=match,
            )
            for entity, match in found.items()
        ]

    def find_similar(self, name: str, settings: SearchSettings) -> dict[EntityId, str]:
        limit = settings.candidate_limit
        key, split = normalize_words(name), split_words(name)
        same = fetch_rows(
            self.connection,
            "SELECT entity, key FROM term WHERE key = ? ORDER BY CAST(substr(entity, 2) AS INTEGER)",
            key,
        )
        worded = (
            fetch_rows(
                self.connection,
                "SELECT entity, key FROM term_words WHERE term_words MATCH ? ORDER BY rank",
                build_any_query(split),
            )
            if split
            else []
        )
        found = self.take_first([*same, *worded], {}, limit)
        return (
            found
            if len(found) == limit
            else self.take_first(
                [*self.find_containing(split), *self.find_by_trigrams(key, settings.trigram_threshold)], found, limit
            )
        )

    def find_containing(self, split: list[str]) -> list[tuple[str | int | None, ...]]:
        wanted = build_any_query([word for word in split if len(word) >= 3])
        return (
            fetch_rows(
                self.connection, "SELECT entity, key FROM term_grams WHERE term_grams MATCH ? ORDER BY rank", wanted
            )
            if wanted
            else []
        )

    def take_first(
        self, found: Sequence[tuple[str | int | None, ...]], earlier: dict[EntityId, str], limit: int
    ) -> dict[EntityId, str]:
        kept = {**earlier}
        for entity, key in found:
            if len(kept) == limit:
                break
            if require_text(entity) not in kept and self.is_findable(require_text(entity)):
                kept[require_text(entity)] = require_text(key)
        return kept

    def find_by_trigrams(self, key: str, threshold: float) -> list[tuple[str | int | None, ...]]:
        pieces = split_trigrams(key)
        return fetch_rows(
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
