import sqlite3

from agent_skills_mcp.atlas.names import normalize, normalize_words, split_trigrams
from agent_skills_mcp.atlas.records import Change
from agent_skills_mcp.atlas.rows import fetch_rows, require_number, require_text
from agent_skills_mcp.atlas.terms import TermStore


class TermIndex:
    def __init__(self, connection: sqlite3.Connection, terms: TermStore) -> None:
        self.connection = connection
        self.terms = terms

    def list_tables(self) -> list[str]:
        return ["term", "term_name", "term_words", "term_grams", "trigram_name", "trigram"]

    def get_schema(self) -> str:
        return """
    CREATE TABLE IF NOT EXISTS term (entity TEXT NOT NULL, key TEXT NOT NULL, PRIMARY KEY (key, entity)) STRICT;
    CREATE TABLE IF NOT EXISTS term_name (
        entity TEXT NOT NULL,
        name TEXT NOT NULL,
        key TEXT NOT NULL,
        PRIMARY KEY (key, entity, name)
    ) STRICT;
    CREATE VIRTUAL TABLE IF NOT EXISTS term_words USING fts5 (entity UNINDEXED, key, tokenize = 'porter unicode61 remove_diacritics 2');
    CREATE VIRTUAL TABLE IF NOT EXISTS term_grams USING fts5 (entity UNINDEXED, key, tokenize = 'trigram');
    CREATE TABLE IF NOT EXISTS trigram_name (
        id INTEGER PRIMARY KEY,
        entity TEXT NOT NULL,
        key TEXT NOT NULL,
        size INTEGER NOT NULL,
        UNIQUE (entity, key)
    ) STRICT;
    CREATE TABLE IF NOT EXISTS trigram (gram TEXT NOT NULL, name INTEGER NOT NULL, PRIMARY KEY (gram, name)) STRICT, WITHOUT ROWID;
    """

    def apply_change(self, change: Change) -> None:
        body = change.body
        if body.set_label or body.aliases_added or body.aliases_removed:
            self.remove_entity(change.entity)
            self.add_entity(change.entity)

    def remove_entity(self, entity: str) -> None:
        if held := fetch_rows(self.connection, "SELECT id, key FROM trigram_name WHERE entity = ?", entity):
            self.connection.executemany(
                "DELETE FROM trigram WHERE gram = ? AND name = ?",
                [(gram, require_number(name)) for name, key in held for gram in split_trigrams(require_text(key))],
            )
            for table in ("term", "term_name", "term_words", "term_grams", "trigram_name"):
                self.connection.execute(f"DELETE FROM {table} WHERE entity = ?", (entity,))

    def add_entity(self, entity: str) -> None:
        names = self.terms.list_names(entity)
        keys = sorted({normalize_words(name) for name in names if normalize_words(name)})
        for table in ("term", "term_words", "term_grams"):
            self.connection.executemany(f"INSERT INTO {table} VALUES (?, ?)", [(entity, key) for key in keys])
        self.connection.executemany(
            "INSERT OR IGNORE INTO term_name VALUES (?, ?, ?)",
            [(entity, name, key) for name in names if (key := normalize(name))],
        )
        for key in keys:
            pieces = split_trigrams(key)
            [(name,)] = fetch_rows(
                self.connection,
                "INSERT INTO trigram_name (entity, key, size) VALUES (?, ?, ?) RETURNING id",
                entity,
                key,
                len(pieces),
            )
            self.connection.executemany("INSERT INTO trigram VALUES (?, ?)", [(gram, name) for gram in pieces])
