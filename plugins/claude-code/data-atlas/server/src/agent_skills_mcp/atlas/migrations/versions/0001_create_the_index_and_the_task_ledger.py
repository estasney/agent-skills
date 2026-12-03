"""create the index and the task ledger

Revision ID: 0001
Revises:
Create Date: 2026-12-03

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "claim",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False, comment="Statement kind."),
        sa.Column(
            "state",
            sa.Text(),
            nullable=True,
            comment="unverified, upheld, rejected, contested or stale. Stale: cites a revision other than the latest reading's, and that reading does not keep it. Rejected is never stale.",
        ),
        sa.Column("producer_kind", sa.Text(), nullable=False),
        sa.Column("producer_name", sa.Text(), nullable=False),
        sa.Column(
            "evidence_kind",
            sa.Text(),
            nullable=False,
            comment="'passage' or 'report'. A report has no document, revision or lines.",
        ),
        sa.Column("document", sa.Text(), nullable=True),
        sa.Column("revision", sa.Text(), nullable=True),
        sa.Column("first_line", sa.Integer(), nullable=True),
        sa.Column("last_line", sa.Integer(), nullable=True),
        sa.Column("recorded", sa.Text(), nullable=False),
        sa.Column("record", sa.Text(), nullable=False, comment="The claim as JSON."),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_claim")),
        comment="Every claim and its state. Keys look like 'field:crm/public/customer/email'. Times are UTC ISO 8601.",
        sqlite_strict=True,
    )
    with op.batch_alter_table("claim", schema=None) as batch_op:
        batch_op.create_index("claim_document", ["document", "revision"], unique=False)

    op.create_table(
        "reading",
        sa.Column("id", sa.Integer(), nullable=False, comment="Orders readings with equal times."),
        sa.Column("document", sa.Text(), nullable=False),
        sa.Column("revision", sa.Text(), nullable=False),
        sa.Column("recorded", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reading")),
        comment="A revision of a document seen at a time. The latest reading sets the revision claims must cite.",
        sqlite_strict=True,
    )
    with op.batch_alter_table("reading", schema=None) as batch_op:
        batch_op.create_index("reading_document", ["document", "recorded"], unique=False)

    op.create_table(
        "source_file",
        sa.Column("path", sa.Text(), nullable=False, comment="Relative to the atlas directory."),
        sa.Column("loaded_bytes", sa.Integer(), nullable=False),
        sa.Column("loaded_lines", sa.Integer(), nullable=False),
        sa.Column("tail_start", sa.Integer(), nullable=False, comment="Offset of the last loaded line."),
        sa.Column(
            "tail_hash",
            sa.Text(),
            nullable=False,
            comment="Hash of the last loaded line, to notice a rewritten file.",
        ),
        sa.PrimaryKeyConstraint("path", name=op.f("pk_source_file")),
        comment="How far the index has loaded each JSON Lines file.",
        sqlite_strict=True,
    )
    op.create_table(
        "source_match",
        sa.Column("home", sa.Text(), nullable=False, comment="The key of the system or codebase."),
        sa.Column("pattern", sa.Text(), nullable=False),
        sa.Column("document", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("home", "pattern", "document", name=op.f("pk_source_match")),
        comment="A document a source plan pattern of the home found. A later plan that misses it marks it gone.",
    )
    op.create_table(
        "task",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False, comment="'extract' or 'review'."),
        sa.Column("document", sa.Text(), nullable=False),
        sa.Column("revision", sa.Text(), nullable=False),
        sa.Column("first_line", sa.Integer(), nullable=False),
        sa.Column("last_line", sa.Integer(), nullable=False),
        sa.Column(
            "lines",
            sa.JSON(),
            nullable=False,
            comment="The unit's text at planning time, so worker and verifier read the same lines.",
        ),
        sa.Column("about", sa.Text(), nullable=False, comment="Key of the thing the unit's document is about."),
        sa.Column("state", sa.Text(), nullable=False, comment="pending, claimed, judging, done, failed or superseded."),
        sa.Column(
            "lease",
            sa.Integer(),
            nullable=True,
            comment="The latest lease. Older leases cannot submit.",
        ),
        sa.Column(
            "worker_name",
            sa.Text(),
            nullable=True,
            comment="Agent of the latest lease. Kept when done, so that agent never reviews the unit.",
        ),
        sa.Column("worker_model", sa.Text(), nullable=True),
        sa.Column(
            "leased_at",
            sa.Integer(),
            nullable=True,
            comment="Lease start, in whole microseconds since the epoch, so stored and read times compare equal.",
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, comment="Refused submissions."),
        sa.Column(
            "problems",
            sa.JSON(none_as_null=True),
            nullable=True,
            comment="Problems of the latest refused submission.",
        ),
        sa.Column(
            "to_judge",
            sa.JSON(none_as_null=True),
            nullable=True,
            comment="Claim ids a judging verifier must judge.",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_task")),
        sa.UniqueConstraint("document", "revision", "first_line", "last_line", "kind", name=op.f("uq_task_document")),
        comment="A unit of source: waiting, held by an agent, or ended.",
    )
    with op.batch_alter_table("task", schema=None) as batch_op:
        batch_op.create_index("task_by_kind_state", ["kind", "state"], unique=False)

    op.create_table(
        "verdict",
        sa.Column("id", sa.Integer(), nullable=False, comment="Orders verdicts with equal times."),
        sa.Column("claim", sa.Text(), nullable=False, comment="The judged claim."),
        sa.Column("outcome", sa.Text(), nullable=False, comment="'upheld' or 'rejected'."),
        sa.Column("producer_kind", sa.Text(), nullable=False),
        sa.Column("producer_name", sa.Text(), nullable=False),
        sa.Column("recorded", sa.Text(), nullable=False),
        sa.Column("record", sa.Text(), nullable=False, comment="The whole verdict as JSON."),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_verdict")),
        comment="A judgment on a claim.",
        sqlite_strict=True,
    )
    op.create_table(
        "kept",
        sa.Column("reading", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["reading"], ["reading.id"], name=op.f("fk_kept_reading_reading")),
        sa.PrimaryKeyConstraint("reading", "claim", name=op.f("pk_kept")),
        sqlite_strict=True,
    )
    op.create_table(
        "access",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("process", sa.Text(), nullable=False),
        sa.Column("asset", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False, comment="'read' or 'write'."),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_access_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_access")),
        comment="The process reads or writes the asset (dataset or field).",
        sqlite_strict=True,
    )
    with op.batch_alter_table("access", schema=None) as batch_op:
        batch_op.create_index("access_asset", ["asset"], unique=False)

    op.create_table(
        "concept_relation",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("relation", sa.Text(), nullable=False),
        sa.Column("other", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_concept_relation_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_concept_relation")),
        comment="A relation between two concepts.",
        sqlite_strict=True,
    )
    op.create_table(
        "derivation",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("target", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("transformation", sa.Text(), nullable=False),
        sa.Column(
            "direct",
            sa.Integer(),
            nullable=False,
            comment="1 where the source supplies the value (identity, transformation, aggregation). 0 where it only selects rows or values (join, filter, others).",
        ),
        sa.Column("process", sa.Text(), nullable=True, comment="The process that does it."),
        sa.Column("expression", sa.Text(), nullable=True, comment="Source text that computes the target."),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_derivation_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_derivation")),
        comment="The target gets data from the source.",
        sqlite_strict=True,
    )
    with op.batch_alter_table("derivation", schema=None) as batch_op:
        batch_op.create_index("derivation_source", ["source"], unique=False)
        batch_op.create_index("derivation_target", ["target"], unique=False)

    op.create_table(
        "description",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_description_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_description")),
        comment="A description of the subject.",
        sqlite_strict=True,
    )
    op.create_table(
        "formula",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("concept", sa.Text(), nullable=False),
        sa.Column("expression", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_formula_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_formula")),
        comment="The concept, computed by the expression from the formula_input fields.",
        sqlite_strict=True,
    )
    op.create_table(
        "formula_input",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("field", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_formula_input_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_formula_input")),
        comment="A field that a formula reads.",
        sqlite_strict=True,
    )
    op.create_table(
        "gap",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("missing", sa.Text(), nullable=False, comment="derivation, access or meaning."),
        sa.Column("cause", sa.Text(), nullable=False, comment="Why the statement is missing."),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_gap_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_gap")),
        comment="A statement of the subject known to be missing.",
        sqlite_strict=True,
    )
    op.create_table(
        "lease",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("task", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["task"], ["task.id"], name=op.f("fk_lease_task_task")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_lease")),
        comment="One worker's hold on a task. Its id is the lease id.",
    )
    op.create_table(
        "meaning",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("asset", sa.Text(), nullable=False),
        sa.Column("concept", sa.Text(), nullable=False),
        sa.Column("match", sa.Text(), nullable=False, comment="exact, narrower, broader or related."),
        sa.Column(
            "restriction", sa.Text(), nullable=True, comment="For narrower: the condition that selects the part."
        ),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_meaning_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_meaning")),
        comment="The asset stores the concept.",
        sqlite_strict=True,
    )
    with op.batch_alter_table("meaning", schema=None) as batch_op:
        batch_op.create_index("meaning_concept", ["concept"], unique=False)

    op.create_table(
        "mention",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("key", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_mention_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mention")),
        comment="Each thing a claim is about, in any state. A declaration is about its thing.",
        sqlite_strict=True,
    )
    with op.batch_alter_table("mention", schema=None) as batch_op:
        batch_op.create_index("mention_key", ["key"], unique=False)

    op.create_table(
        "name",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_name_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_name")),
        comment="A name a claim gives the subject, besides its key's last name.",
        sqlite_strict=True,
    )
    op.create_table(
        "relationship",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("left_dataset", sa.Text(), nullable=False),
        sa.Column("right_dataset", sa.Text(), nullable=False),
        sa.Column("cardinality", sa.Text(), nullable=False, comment="Left records to right records."),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_relationship_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_relationship")),
        comment="Records match where each left field equals the right field at its relationship_field position.",
        sqlite_strict=True,
    )
    op.create_table(
        "relationship_field",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("left_field", sa.Text(), nullable=False),
        sa.Column("right_field", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_relationship_field_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_relationship_field")),
        comment="One pair of matching fields of a relationship.",
        sqlite_strict=True,
    )
    op.create_table(
        "rule_scope",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False, comment="The claim that states the row."),
        sa.Column("rule", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Text(),
            nullable=False,
            comment="'required': readers must apply the rule. 'holds': the data satisfies it.",
        ),
        sa.Column(
            "having_field",
            sa.Text(),
            nullable=True,
            comment="Limits a system scope to its datasets with a field of this name.",
        ),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_rule_scope_claim_claim")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rule_scope")),
        comment="A rule and a thing that it applies to.",
        sqlite_strict=True,
    )
    with op.batch_alter_table("rule_scope", schema=None) as batch_op:
        batch_op.create_index("rule_scope_scope", ["scope"], unique=False)

    op.create_table(
        "thing",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column(
            "container",
            sa.Text(),
            nullable=True,
            comment="Key of the holding system, codebase or dataset.",
        ),
        sa.Column("name", sa.Text(), nullable=False, comment="Last name of the key."),
        sa.Column("claim", sa.Text(), nullable=False, comment="The declaration in force."),
        sa.ForeignKeyConstraint(["claim"], ["claim.id"], name=op.f("fk_thing_claim_claim")),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_thing")),
        comment="A declared thing. This table and those below hold claims neither rejected nor stale.",
        sqlite_strict=True,
    )
    with op.batch_alter_table("thing", schema=None) as batch_op:
        batch_op.create_index("thing_container", ["container"], unique=False)

    op.execute(
        sa.text(
            """
            create view rule_in_scope (claim, rule, scope, status) as
            select claim, rule, scope, status from rule_scope where having_field is null
            union
            select rule_scope.claim, rule_scope.rule, dataset.key, rule_scope.status
            from rule_scope
            join thing as dataset on dataset.container = rule_scope.scope and dataset.kind = 'dataset'
            join thing as field on field.container = dataset.key and field.kind = 'field'
            where lower(field.name) = lower(rule_scope.having_field)
            """
        )
    )


def downgrade() -> None:
    op.execute(sa.text("drop view rule_in_scope"))
    with op.batch_alter_table("thing", schema=None) as batch_op:
        batch_op.drop_index("thing_container")

    op.drop_table("thing")
    with op.batch_alter_table("rule_scope", schema=None) as batch_op:
        batch_op.drop_index("rule_scope_scope")

    op.drop_table("rule_scope")
    op.drop_table("relationship_field")
    op.drop_table("relationship")
    op.drop_table("name")
    with op.batch_alter_table("mention", schema=None) as batch_op:
        batch_op.drop_index("mention_key")

    op.drop_table("mention")
    with op.batch_alter_table("meaning", schema=None) as batch_op:
        batch_op.drop_index("meaning_concept")

    op.drop_table("meaning")
    op.drop_table("lease")
    op.drop_table("gap")
    op.drop_table("formula_input")
    op.drop_table("formula")
    op.drop_table("description")
    with op.batch_alter_table("derivation", schema=None) as batch_op:
        batch_op.drop_index("derivation_target")
        batch_op.drop_index("derivation_source")

    op.drop_table("derivation")
    op.drop_table("concept_relation")
    with op.batch_alter_table("access", schema=None) as batch_op:
        batch_op.drop_index("access_asset")

    op.drop_table("access")
    op.drop_table("kept")
    op.drop_table("verdict")
    with op.batch_alter_table("task", schema=None) as batch_op:
        batch_op.drop_index("task_by_kind_state")

    op.drop_table("task")
    op.drop_table("source_match")
    op.drop_table("source_file")
    with op.batch_alter_table("reading", schema=None) as batch_op:
        batch_op.drop_index("reading_document")

    op.drop_table("reading")
    with op.batch_alter_table("claim", schema=None) as batch_op:
        batch_op.drop_index("claim_document")

    op.drop_table("claim")
