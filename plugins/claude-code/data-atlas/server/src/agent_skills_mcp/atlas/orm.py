"""
The tables of `.work/atlas.sqlite`: the derived index of an atlas, how far the index has loaded each file, and the
task ledger. Alembic owns the schema: a change here needs a migration in `migrations/versions/`.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import JSON, Column, ForeignKey, Index, Integer, MetaData, Table, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

views = MetaData()
"""Views that a migration creates. Alembic does not compare them, because they are not in `Base.metadata`."""

rule_in_scope = Table(
    "rule_in_scope",
    views,
    Column("claim", Text, comment="The claim of the scope."),
    Column("rule", Text),
    Column("scope", Text, comment="The thing that the rule applies to."),
    Column("status", Text, comment="'required' or 'holds'."),
    comment=(
        "Each scope of a rule on the thing it applies to. A scope on a system that names a field applies to each "
        "dataset of the system that has a field of that name."
    ),
)


@dataclass(frozen=True)
class ColumnDescription:
    name: str
    comment: str | None


@dataclass(frozen=True)
class TableDescription:
    name: str
    comment: str | None
    columns: tuple[ColumnDescription, ...]


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class Derived(Base):
    """
    A table of the index. The index is derived from the claim, verdict and reading files, so a rebuild empties
    every such table, the load offsets in `source_file` included.
    """

    __abstract__ = True


def claim_key() -> Mapped[str]:
    return mapped_column(Text, ForeignKey("claim.id"), comment="The claim that states the row.")


class Claim(Derived):
    __tablename__ = "claim"
    __table_args__ = (
        Index("claim_document", "document", "revision"),
        {
            "sqlite_strict": True,
            "comment": (
                "Every claim, with its state. A thing is known by its key, such as 'field:crm/public/customer/email'. "
                "Times are UTC in ISO 8601."
            ),
        },
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, comment="The kind of the statement.")
    # Null only inside the transaction that adds the claim, until `index.refresh_state` works the state out. A
    # reader, an agent's SQL included, never sees it.
    state: Mapped[str | None] = mapped_column(
        Text,
        comment=(
            "unverified, upheld, rejected, contested or stale. A claim is stale when it cites a revision of a "
            "document that is not the revision of its latest reading, and that reading does not keep it. A rejected "
            "claim is never stale."
        ),
    )
    producer_kind: Mapped[str] = mapped_column(Text)
    producer_name: Mapped[str] = mapped_column(Text)
    evidence_kind: Mapped[str] = mapped_column(
        Text, comment="'passage' or 'report'. A report has no document, revision or lines."
    )
    document: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[str | None] = mapped_column(Text)
    first_line: Mapped[int | None] = mapped_column(Integer)
    last_line: Mapped[int | None] = mapped_column(Integer)
    recorded: Mapped[str] = mapped_column(Text)
    record: Mapped[str] = mapped_column(Text, comment="The whole claim as JSON.")


class Mention(Derived):
    __tablename__ = "mention"
    __table_args__ = (
        Index("mention_key", "key"),
        {
            "sqlite_strict": True,
            "comment": (
                "Each thing that a claim is about, for claims in every state. "
                "A declaration is about the thing it declares."
            ),
        },
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim: Mapped[str] = claim_key()
    key: Mapped[str] = mapped_column(Text)


class Reading(Derived):
    __tablename__ = "reading"
    __table_args__ = (
        Index("reading_document", "document", "recorded"),
        {
            "sqlite_strict": True,
            "comment": (
                "The atlas saw the document at the revision at the time recorded. The latest reading of a document "
                "decides which revision its claims must cite."
            ),
        },
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, comment="Orders readings that have the same time.")
    document: Mapped[str] = mapped_column(Text)
    revision: Mapped[str] = mapped_column(Text)
    recorded: Mapped[str] = mapped_column(Text)


class Kept(Derived):
    __tablename__ = "kept"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": (
                "A claim that a reading keeps: it cites another revision of the document, and its quote still "
                "occurs in the revision read. While the reading is the latest of its document, the claim is not "
                "stale."
            ),
        },
    )

    reading: Mapped[int] = mapped_column(Integer, ForeignKey("reading.id"), primary_key=True)
    # No foreign key, as for a verdict: the index still loads a reading whose kept claim is missing from the files.
    claim: Mapped[str] = mapped_column(Text, primary_key=True)


class Verdict(Derived):
    __tablename__ = "verdict"
    __table_args__ = ({"sqlite_strict": True, "comment": "A judgment on a claim."},)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, comment="Orders verdicts that have the same time.")
    # No foreign key: a person may judge a claim that the index has not loaded.
    claim: Mapped[str] = mapped_column(Text, comment="The judged claim.")
    outcome: Mapped[str] = mapped_column(Text, comment="'upheld' or 'rejected'.")
    producer_kind: Mapped[str] = mapped_column(Text)
    producer_name: Mapped[str] = mapped_column(Text)
    recorded: Mapped[str] = mapped_column(Text)
    record: Mapped[str] = mapped_column(Text, comment="The whole verdict as JSON.")


class Thing(Derived):
    __tablename__ = "thing"
    __table_args__ = (
        Index("thing_container", "container"),
        {
            "sqlite_strict": True,
            "comment": "A declared thing. This table and those below hold the claims that are neither rejected nor stale.",
        },
    )

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    container: Mapped[str | None] = mapped_column(
        Text, comment="The key of the system, codebase or dataset that holds the thing."
    )
    name: Mapped[str] = mapped_column(Text, comment="The last name of the key.")
    claim: Mapped[str] = mapped_column(Text, ForeignKey("claim.id"), comment="The declaration in force.")


class Name(Derived):
    __tablename__ = "name"
    __table_args__ = (
        {"sqlite_strict": True, "comment": "A name that a claim gives the subject, besides the last name of its key."},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim: Mapped[str] = claim_key()
    subject: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)


class Description(Derived):
    __tablename__ = "description"
    __table_args__ = ({"sqlite_strict": True, "comment": "A description of the subject."},)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim: Mapped[str] = claim_key()
    subject: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)


class Derivation(Derived):
    __tablename__ = "derivation"
    __table_args__ = (
        Index("derivation_target", "target"),
        Index("derivation_source", "source"),
        {"sqlite_strict": True, "comment": "The target gets data from the source."},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim: Mapped[str] = claim_key()
    target: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    transformation: Mapped[str] = mapped_column(Text)
    direct: Mapped[int] = mapped_column(
        Integer,
        comment=(
            "1 where the source supplies the value (identity, transformation, aggregation), and 0 where it only "
            "decides which rows or which value (join, filter and others)."
        ),
    )
    process: Mapped[str | None] = mapped_column(Text, comment="The process that does it.")
    expression: Mapped[str | None] = mapped_column(Text, comment="The source text that computes the target.")


class Access(Derived):
    __tablename__ = "access"
    __table_args__ = (
        Index("access_asset", "asset"),
        {"sqlite_strict": True, "comment": "The process reads or writes the asset, a dataset or a field."},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim: Mapped[str] = claim_key()
    process: Mapped[str] = mapped_column(Text)
    asset: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(Text, comment="'read' or 'write'.")


class Meaning(Derived):
    __tablename__ = "meaning"
    __table_args__ = (
        Index("meaning_concept", "concept"),
        {"sqlite_strict": True, "comment": "The asset stores the concept."},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim: Mapped[str] = claim_key()
    asset: Mapped[str] = mapped_column(Text)
    concept: Mapped[str] = mapped_column(Text)
    match: Mapped[str] = mapped_column(Text, comment="exact, narrower (part of the concept), broader or related.")
    restriction: Mapped[str | None] = mapped_column(
        Text, comment="The condition that selects the part for a narrower match."
    )


class ConceptRelation(Derived):
    __tablename__ = "concept_relation"
    __table_args__ = ({"sqlite_strict": True, "comment": "A relation between two concepts."},)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim: Mapped[str] = claim_key()
    subject: Mapped[str] = mapped_column(Text)
    relation: Mapped[str] = mapped_column(Text)
    other: Mapped[str] = mapped_column(Text)


class Relationship(Derived):
    __tablename__ = "relationship"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": (
                "Records of the two datasets match where each left field equals the right field at the same "
                "position in relationship_field."
            ),
        },
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim: Mapped[str] = claim_key()
    left_dataset: Mapped[str] = mapped_column(Text)
    right_dataset: Mapped[str] = mapped_column(Text)
    cardinality: Mapped[str] = mapped_column(Text, comment="Counts left records to right records.")


class RelationshipField(Derived):
    __tablename__ = "relationship_field"
    __table_args__ = ({"sqlite_strict": True, "comment": "One pair of matching fields of a relationship."},)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim: Mapped[str] = claim_key()
    position: Mapped[int] = mapped_column(Integer)
    left_field: Mapped[str] = mapped_column(Text)
    right_field: Mapped[str] = mapped_column(Text)


class RuleScope(Derived):
    __tablename__ = "rule_scope"
    __table_args__ = (
        Index("rule_scope_scope", "scope"),
        {"sqlite_strict": True, "comment": "A rule and a thing that it applies to."},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim: Mapped[str] = claim_key()
    rule: Mapped[str] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(
        Text,
        comment=(
            "'required': a reader of the scope must apply the rule. "
            "'holds': the data in the scope already satisfies it."
        ),
    )
    having_field: Mapped[str | None] = mapped_column(
        Text, comment="Limits a scope on a system to its datasets that have a field of that name."
    )


class Formula(Derived):
    __tablename__ = "formula"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": "The concept is computed by the expression from the fields in formula_input.",
        },
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim: Mapped[str] = claim_key()
    concept: Mapped[str] = mapped_column(Text)
    expression: Mapped[str] = mapped_column(Text)


class FormulaInput(Derived):
    __tablename__ = "formula_input"
    __table_args__ = ({"sqlite_strict": True, "comment": "A field that a formula reads."},)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim: Mapped[str] = claim_key()
    field: Mapped[str] = mapped_column(Text)


class Gap(Derived):
    __tablename__ = "gap"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": "The atlas knows that it does not know the missing statement of the subject.",
        },
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    claim: Mapped[str] = claim_key()
    subject: Mapped[str] = mapped_column(Text)
    missing: Mapped[str] = mapped_column(Text, comment="derivation, access or meaning.")
    cause: Mapped[str] = mapped_column(Text, comment="Why the statement is missing.")


class SourceFile(Derived):
    __tablename__ = "source_file"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": "How far the index has loaded each JSON Lines file of the atlas.",
        },
    )

    path: Mapped[str] = mapped_column(Text, primary_key=True, comment="Relative to the atlas directory.")
    loaded_bytes: Mapped[int] = mapped_column(Integer)
    loaded_lines: Mapped[int] = mapped_column(Integer)
    tail_start: Mapped[int] = mapped_column(Integer, comment="Where the last loaded line starts.")
    tail_hash: Mapped[str] = mapped_column(
        Text, comment="The hash of the last loaded line, so that a file that was rewritten is noticed."
    )


class Task(Base):
    __tablename__ = "task"
    __table_args__ = (
        UniqueConstraint("document", "revision", "first_line", "last_line", "kind"),
        Index("task_by_kind_state", "kind", "state"),
        {"comment": "A unit of source that waits for an agent, is held by one, or has ended."},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, comment="'extract' or 'review'.")
    document: Mapped[str] = mapped_column(Text)
    revision: Mapped[str] = mapped_column(Text)
    first_line: Mapped[int] = mapped_column(Integer)
    last_line: Mapped[int] = mapped_column(Integer)
    lines: Mapped[list[str]] = mapped_column(
        JSON, comment="The text of the unit at planning time, so that a worker and its verifier read the same lines."
    )
    about: Mapped[str] = mapped_column(Text, comment="The key of the thing that the unit's document is about.")
    state: Mapped[str] = mapped_column(Text, comment="pending, claimed, judging, done, failed or superseded.")
    lease: Mapped[int | None] = mapped_column(
        Integer, comment="The latest lease. A submission under an older lease of the task is refused."
    )
    worker_name: Mapped[str | None] = mapped_column(
        Text, comment="The agent of the latest lease. A done task keeps it, so that the agent never reviews the unit."
    )
    worker_model: Mapped[str | None] = mapped_column(Text)
    leased_at: Mapped[int | None] = mapped_column(
        Integer,
        comment=(
            "Microseconds since the epoch when the lease started. Whole microseconds, so that a stored time "
            "compares equal to the time that the caller read."
        ),
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, comment="The count of refused submissions.")
    problems: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True), comment="The problems of the latest refused submission."
    )
    to_judge: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True), comment="The ids of the claims that a judging verifier must judge."
    )


class Lease(Base):
    __tablename__ = "lease"
    __table_args__ = ({"comment": "One claim of a task by one worker. Its id is the lease id."},)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task: Mapped[int] = mapped_column(Integer, ForeignKey("task.id"))


class SourceMatch(Base):
    __tablename__ = "source_match"
    __table_args__ = (
        {
            "comment": (
                "A document that a pattern of an earlier source plan of the home found. A later plan with the same "
                "pattern counts a document that is no longer found as gone."
            )
        },
    )

    home: Mapped[str] = mapped_column(Text, primary_key=True, comment="The key of the system or codebase.")
    pattern: Mapped[str] = mapped_column(Text, primary_key=True)
    document: Mapped[str] = mapped_column(Text, primary_key=True)


def derived_tables() -> list[Table]:
    """The tables of the index in the order of their foreign keys. Delete their rows in the reverse order."""
    derived = {mapper.local_table for mapper in Base.registry.mappers if issubclass(mapper.class_, Derived)}
    return [table for table in Base.metadata.sorted_tables if table in derived]


def describe_tables(tables: Iterable[Table]) -> list[TableDescription]:
    """The tables in the order given, each with its columns in the order of the table."""
    return [
        TableDescription(
            name=table.name,
            comment=table.comment,
            columns=tuple(ColumnDescription(name=column.name, comment=column.comment) for column in table.columns),
        )
        for table in tables
    ]
