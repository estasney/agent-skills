"""create tables

Revision ID: e816790ad858
Revises:
Create Date: 2026-12-24 03:14:58.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e816790ad858"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "entity",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("label_key", sa.Text(), nullable=False),
        sa.Column("description_key", sa.Text(), nullable=False),
        sa.Column("merged_into", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["merged_into"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sqlite_strict=True,
    )
    op.create_index("entity_merged_into", "entity", ["merged_into"], unique=False)
    op.create_index("entity_terms", "entity", ["label_key", "description_key"], unique=False)

    op.create_table(
        "setting",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("name"),
        sqlite_strict=True,
    )
    op.create_table(
        "survey",
        sa.Column("location", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("location"),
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
        "change",
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("entity", sa.Integer(), nullable=False),
        sa.Column("agent", sa.Text(), nullable=False),
        sa.Column("at", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("number"),
        sqlite_autoincrement=True,
        sqlite_strict=True,
    )
    op.create_index("change_entity", "change", ["entity"], unique=False)

    op.create_table(
        "file",
        sa.Column("entity", sa.Integer(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "kind = 'file' AND version IS NOT NULL AND state IS NOT NULL AND state IN ('listed', 'unlisted', 'changed', 'unreadable', 'missing') OR kind = 'directory' AND version IS NULL AND reason IS NULL AND state IS NULL"
        ),
        sa.ForeignKeyConstraint(
            ["entity", "version"],
            ["version.file", "version.id"],
            name="file_version",
            initially="DEFERRED",
            deferrable=True,
            use_alter=True,
        ),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("entity"),
        sa.UniqueConstraint("path"),
        sqlite_strict=True,
    )
    op.create_table(
        "name",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("entity", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("words", sa.Text(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("entity", "name"),
        sqlite_strict=True,
    )
    op.create_index("name_key", "name", ["key"], unique=False)
    op.create_index("name_same_words", "name", ["words"], unique=False)

    op.create_table(
        "unopened",
        sa.Column("location", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["location"],
            ["survey.location"],
        ),
        sa.PrimaryKeyConstraint("location", "path"),
        sqlite_strict=True,
    )
    op.create_table(
        "version",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("file", sa.Integer(), nullable=False),
        sa.Column("hash", sa.Text(), nullable=False),
        sa.Column("is_text", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["file"], ["file.entity"], initially="DEFERRED", deferrable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("file", "hash", "is_text"),
        sa.UniqueConstraint("file", "id"),
        sqlite_strict=True,
    )
    op.create_table(
        "chunk",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("start", sa.Integer(), nullable=False),
        sa.Column("stop", sa.Integer(), nullable=False),
        sa.Column("stage", sa.Text(), nullable=False),
        sa.CheckConstraint("stage IN ('mark', 'resolve', 'done')"),
        sa.ForeignKeyConstraint(
            ["version"],
            ["version.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("version", "start"),
        sqlite_strict=True,
    )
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
        sqlite_strict=True,
    )
    op.create_index("lease_chunk", "lease", ["chunk", "held_until"], unique=False)

    op.create_table(
        "item",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("chunk", sa.Integer(), nullable=False),
        sa.Column("lease", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("committed", sa.Integer(), nullable=False),
        sa.Column("entity", sa.Integer(), nullable=True),
        sa.Column("decided_in", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "committed = 0 AND entity IS NULL AND decided_in IS NULL OR committed = 1 AND entity IS NULL AND decided_in IS NULL OR committed = 1 AND entity IS NOT NULL AND decided_in IS NOT NULL"
        ),
        sa.ForeignKeyConstraint(
            ["chunk"],
            ["chunk.id"],
        ),
        sa.ForeignKeyConstraint(
            ["decided_in"],
            ["lease.id"],
        ),
        sa.ForeignKeyConstraint(
            ["entity"],
            ["entity.id"],
        ),
        sa.ForeignKeyConstraint(
            ["lease"],
            ["lease.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("chunk", "name"),
        sqlite_strict=True,
    )
    op.create_index("item_entity", "item", ["entity"], unique=False)

    op.create_table(
        "mention",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("item", sa.Integer(), nullable=False),
        sa.Column("lease", sa.Integer(), nullable=False),
        sa.Column("start", sa.Integer(), nullable=False),
        sa.Column("stop", sa.Integer(), nullable=False),
        sa.Column("line", sa.Integer(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["item"],
            ["item.id"],
        ),
        sa.ForeignKeyConstraint(
            ["lease"],
            ["lease.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("item", "start", "stop"),
        sqlite_strict=True,
    )
    op.execute(
        "CREATE VIRTUAL TABLE name_words USING fts5 "
        "(words, content = 'name', content_rowid = 'id', tokenize = 'porter unicode61 remove_diacritics 2')"
    )
    op.execute(
        "CREATE VIRTUAL TABLE name_grams USING fts5 "
        "(words, content = 'name', content_rowid = 'id', tokenize = 'trigram')"
    )
    op.execute(
        "CREATE TRIGGER name_indexed AFTER INSERT ON name BEGIN "
        "INSERT INTO name_words (rowid, words) VALUES (new.id, new.words); "
        "INSERT INTO name_grams (rowid, words) VALUES (new.id, new.words); END"
    )
    op.execute(
        "CREATE TRIGGER change_kept BEFORE UPDATE ON change "
        "BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END"
    )
    op.execute(
        "CREATE TRIGGER change_never_removed BEFORE DELETE ON change "
        "BEGIN SELECT RAISE(ABORT, 'the change log is append-only'); END"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DROP TRIGGER change_never_removed")
    op.execute("DROP TRIGGER change_kept")
    op.execute("DROP TRIGGER name_indexed")
    op.execute("DROP TABLE name_grams")
    op.execute("DROP TABLE name_words")
    op.drop_table("mention")
    op.drop_index("item_entity", table_name="item")
    op.drop_table("item")
    op.drop_index("lease_chunk", table_name="lease")
    op.drop_table("lease")
    op.drop_table("chunk")
    op.drop_table("version")
    op.drop_table("unopened")
    op.drop_index("name_same_words", table_name="name")
    op.drop_index("name_key", table_name="name")
    op.drop_table("name")
    op.drop_table("file")
    op.drop_index("change_entity", table_name="change")
    op.drop_table("change")
    op.drop_table("trigram")
    op.drop_table("survey")
    op.drop_table("setting")
    op.drop_index("entity_terms", table_name="entity")
    op.drop_index("entity_merged_into", table_name="entity")
    op.drop_table("entity")
