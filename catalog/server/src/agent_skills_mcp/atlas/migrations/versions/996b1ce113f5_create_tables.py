from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "996b1ce113f5"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def create_tables() -> None:
    op.create_table(
        "counter",
        sa.Column("prefix", sa.Text(), nullable=False),
        sa.Column("last", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("prefix"),
        sqlite_strict=True,
    )
    op.create_table(
        "entity", sa.Column("id", sa.Text(), nullable=False), sa.PrimaryKeyConstraint("id"), sqlite_strict=True
    )
    op.create_table(
        "latest_listing",
        sa.Column("location", sa.Text(), nullable=False),
        sa.Column("entries", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("location"),
        sqlite_strict=True,
    )
    op.create_table(
        "reference",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("agent", sa.Text(), nullable=False),
        sa.Column("material", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("agent", "material"),
        sqlite_strict=True,
    )
    op.create_table(
        "setting",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("name"),
        sqlite_strict=True,
    )
    op.create_table(
        "trigram",
        sa.Column("gram", sa.Text(), nullable=False),
        sa.Column("name", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("gram", "name"),
        sqlite_strict=True,
        sqlite_with_rowid=False,
    )
    op.create_table(
        "alias",
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("alias", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("entity", "alias"),
        sqlite_strict=True,
    )
    op.create_table(
        "change",
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("agent", sa.Text(), nullable=False),
        sa.Column("at", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("number"),
        sa.UniqueConstraint("entity", "seq"),
        sqlite_autoincrement=True,
        sqlite_strict=True,
    )
    op.create_table(
        "current",
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("property", sa.Text(), nullable=False),
        sa.Column("value_type", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["property"],
            ["entity.id"],
        ),
        sa.ForeignKeyConstraint(
            ["subject"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("statement"),
        sqlite_strict=True,
    )
    op.create_index("current_subject", "current", ["subject", "property"], unique=False)
    op.create_index("current_value", "current", ["property", "value_type", "value"], unique=False)
    op.create_table(
        "description",
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("entity"),
        sqlite_strict=True,
    )
    op.create_index("description_key", "description", ["key"], unique=False)
    op.create_table(
        "description_history",
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("from_seq", sa.Integer(), nullable=False),
        sa.Column("to_seq", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("entity", "from_seq"),
        sqlite_strict=True,
    )
    op.create_table(
        "history",
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("from_seq", sa.Integer(), nullable=False),
        sa.Column("to_seq", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["subject"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("statement"),
        sqlite_strict=True,
    )
    op.create_index("history_subject", "history", ["subject", "from_seq"], unique=False)
    op.create_table(
        "label",
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("entity"),
        sqlite_strict=True,
    )
    op.create_table(
        "label_history",
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=True),
        sa.Column("from_seq", sa.Integer(), nullable=False),
        sa.Column("to_seq", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("entity", "from_seq"),
        sqlite_strict=True,
    )
    op.create_table(
        "listed_text",
        sa.Column("file", sa.Text(), nullable=False),
        sa.Column("version", sa.Text(), nullable=False),
        sa.Column("text", sa.Integer(), nullable=False),
        sa.CheckConstraint("text IN (0, 1)"),
        sa.ForeignKeyConstraint(
            ["file"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("file", "version"),
        sqlite_strict=True,
    )
    op.create_table(
        "redirect",
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("target", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.ForeignKeyConstraint(
            ["target"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("entity"),
        sqlite_strict=True,
    )
    op.create_table(
        "term",
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("key", "entity"),
        sqlite_strict=True,
    )
    op.create_table(
        "term_name",
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("key", "entity", "name"),
        sqlite_strict=True,
    )
    op.create_table(
        "trigram_name",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("entity", "key"),
        sqlite_strict=True,
    )
    op.create_table(
        "unopened",
        sa.Column("location", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["location"],
            ["latest_listing.location"],
        ),
        sa.PrimaryKeyConstraint("location", "path"),
        sqlite_strict=True,
    )
    op.create_table(
        "annotation",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("file", sa.Text(), nullable=False),
        sa.Column("version", sa.Text(), nullable=False),
        sa.Column("start", sa.Integer(), nullable=False),
        sa.Column("stop", sa.Integer(), nullable=False),
        sa.Column("line", sa.Integer(), nullable=False),
        sa.Column("exact", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["file", "version"],
            ["listed_text.file", "listed_text.version"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("file", "version", "start", "stop"),
        sqlite_strict=True,
    )
    op.create_table(
        "chunk",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("file", sa.Text(), nullable=False),
        sa.Column("version", sa.Text(), nullable=False),
        sa.Column("start", sa.Integer(), nullable=False),
        sa.Column("stop", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["file", "version"],
            ["listed_text.file", "listed_text.version"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("file", "version", "start"),
        sqlite_strict=True,
    )
    op.create_table(
        "current_reference",
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("reference", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["reference"],
            ["reference.id"],
        ),
        sa.ForeignKeyConstraint(
            ["statement"],
            ["current.statement"],
        ),
        sa.PrimaryKeyConstraint("statement", "reference"),
        sqlite_strict=True,
    )
    op.create_table(
        "entity_mention",
        sa.Column("annotation", sa.Integer(), nullable=False),
        sa.Column("entity", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["annotation"],
            ["annotation.id"],
        ),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("annotation"),
        sqlite_strict=True,
    )
    op.create_index("entity_mention_entity", "entity_mention", ["entity"], unique=False)
    op.create_table(
        "lease",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("chunk", sa.Integer(), nullable=False),
        sa.Column("held_until", sa.REAL[float](), nullable=False),
        sa.ForeignKeyConstraint(
            ["chunk"],
            ["chunk.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sqlite_autoincrement=True,
        sqlite_strict=True,
    )
    op.create_index("lease_chunk", "lease", ["chunk", "held_until"], unique=False)
    op.create_table(
        "item",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("range", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["range"],
            ["lease.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("range", "name"),
        sqlite_autoincrement=True,
        sqlite_strict=True,
    )
    op.create_table(
        "stage_commit",
        sa.Column("chunk", sa.Integer(), nullable=False),
        sa.Column("stage", sa.Text(), nullable=False),
        sa.Column("lease", sa.Integer(), nullable=False),
        sa.CheckConstraint("stage IN ('mark', 'resolve')"),
        sa.ForeignKeyConstraint(
            ["chunk"],
            ["chunk.id"],
        ),
        sa.ForeignKeyConstraint(
            ["lease"],
            ["lease.id"],
        ),
        sa.PrimaryKeyConstraint("chunk", "stage"),
        sqlite_strict=True,
    )
    op.create_table(
        "decision",
        sa.Column("lease", sa.Integer(), nullable=False),
        sa.Column("item", sa.Integer(), nullable=False),
        sa.Column("entity", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.ForeignKeyConstraint(
            ["item"],
            ["item.id"],
        ),
        sa.ForeignKeyConstraint(
            ["lease"],
            ["lease.id"],
        ),
        sa.PrimaryKeyConstraint("lease", "item"),
        sqlite_strict=True,
    )
    op.create_table(
        "mention",
        sa.Column("item", sa.Integer(), nullable=False),
        sa.Column("annotation", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["annotation"],
            ["annotation.id"],
        ),
        sa.ForeignKeyConstraint(
            ["item"],
            ["item.id"],
        ),
        sa.PrimaryKeyConstraint("item", "annotation"),
        sqlite_strict=True,
    )
    op.create_index("mention_annotation", "mention", ["annotation"], unique=False)


def create_search_tables() -> None:
    op.execute(
        "CREATE VIRTUAL TABLE term_words USING fts5 "
        "(entity UNINDEXED, key, tokenize = 'porter unicode61 remove_diacritics 2')"
    )
    op.execute("CREATE VIRTUAL TABLE term_grams USING fts5 (entity UNINDEXED, key, tokenize = 'trigram')")


def create_triggers() -> None:
    op.execute(
        "CREATE TRIGGER change_kept BEFORE UPDATE ON change "
        "BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END"
    )
    op.execute(
        "CREATE TRIGGER change_never_removed BEFORE DELETE ON change "
        "BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END"
    )
    op.execute(
        "CREATE TRIGGER reference_kept BEFORE UPDATE ON reference "
        "BEGIN SELECT RAISE(ABORT, 'references are append-only'); END"
    )
    op.execute(
        "CREATE TRIGGER reference_never_removed BEFORE DELETE ON reference "
        "BEGIN SELECT RAISE(ABORT, 'references are append-only'); END"
    )


def upgrade() -> None:
    create_tables()
    create_search_tables()
    create_triggers()
