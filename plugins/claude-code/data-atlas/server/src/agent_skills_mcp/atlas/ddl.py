from collections.abc import Iterator

from sqlalchemy import DDL


def build_search_tables() -> Iterator[DDL]:
    yield DDL(
        "CREATE VIRTUAL TABLE term_words USING fts5 "
        "(entity UNINDEXED, key, tokenize = 'porter unicode61 remove_diacritics 2')"
    )
    yield DDL("CREATE VIRTUAL TABLE term_grams USING fts5 (entity UNINDEXED, key, tokenize = 'trigram')")


def build_log_triggers() -> Iterator[DDL]:
    yield DDL(
        "CREATE TRIGGER change_kept BEFORE UPDATE ON change "
        "BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END"
    )
    yield DDL(
        "CREATE TRIGGER change_never_removed BEFORE DELETE ON change "
        "BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END"
    )
    yield DDL(
        "CREATE TRIGGER reference_kept BEFORE UPDATE ON reference "
        "BEGIN SELECT RAISE(ABORT, 'references are append-only'); END"
    )
    yield DDL(
        "CREATE TRIGGER reference_never_removed BEFORE DELETE ON reference "
        "BEGIN SELECT RAISE(ABORT, 'references are append-only'); END"
    )
