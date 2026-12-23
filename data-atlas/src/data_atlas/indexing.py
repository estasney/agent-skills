import sqlite3

from data_atlas.names import grams, normalized, spelled
from data_atlas.records import Change
from data_atlas.rows import number, rows, text
from data_atlas.terms import TermStore


class TermIndex:
    def __init__(self, connection: sqlite3.Connection, terms: TermStore) -> None:
        self.connection = connection
        self.terms = terms

    def tables(self) -> list[str]:
        return ["term", "term_name", "term_words", "term_grams", "trigram_name", "trigram"]

    def schema(self) -> str:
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

    def project(self, change: Change) -> None:
        body = change.body
        if body.set_label or body.aliases_added or body.aliases_removed:
            self.index(change.entity)

    def index(self, entity: str) -> None:
        if held := rows(self.connection, "SELECT id, key FROM trigram_name WHERE entity = ?", entity):
            self.connection.executemany(
                "DELETE FROM trigram WHERE gram = ? AND name = ?",
                [(gram, number(name)) for name, key in held for gram in grams(text(key))],
            )
            for table in ("term", "term_name", "term_words", "term_grams", "trigram_name"):
                self.connection.execute(f"DELETE FROM {table} WHERE entity = ?", (entity,))
        names = self.terms.names(entity)
        keys = sorted({spelled(name) for name in names if spelled(name)})
        for table in ("term", "term_words", "term_grams"):
            self.connection.executemany(f"INSERT INTO {table} VALUES (?, ?)", [(entity, key) for key in keys])
        self.connection.executemany(
            "INSERT OR IGNORE INTO term_name VALUES (?, ?, ?)",
            [(entity, name, key) for name in names if (key := normalized(name))],
        )
        for key in keys:
            pieces = grams(key)
            [(name,)] = rows(
                self.connection,
                "INSERT INTO trigram_name (entity, key, size) VALUES (?, ?, ?) RETURNING id",
                entity,
                key,
                len(pieces),
            )
            self.connection.executemany("INSERT INTO trigram VALUES (?, ?)", [(gram, name) for gram in pieces])
