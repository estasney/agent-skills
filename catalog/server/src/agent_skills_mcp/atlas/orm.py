from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import (
    JSON,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from agent_skills_mcp.atlas.agent_sql import ColumnDescription, TableDescription

views = MetaData()
"""Views a migration creates. Alembic does not compare them."""

rule_in_scope = Table(
    "rule_in_scope",
    views,
    Column("claim", Text, comment="The claim of the scope."),
    Column("rule", Text, comment="The rule key."),
    Column("scope", Text, comment="The thing that the rule applies to."),
    Column("status", Text, comment="'required' or 'holds'."),
    comment=(
        "Each scope of a rule on the thing it applies to. A scope on a system that names a field applies to each "
        "dataset of the system that has a field of that name."
    ),
)

alembic_tables = MetaData()
"""The table that Alembic keeps itself, described here for the schema description of the store."""

alembic_version = Table(
    "alembic_version",
    alembic_tables,
    Column(
        "version_num",
        String(32),
        comment="The revision of the newest migration that the store has: the schema version, such as 0024.",
    ),
    comment="The schema version of the store. Alembic writes it; one row.",
)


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


class Readable(Base):
    """Table atlas_query reads."""

    __abstract__ = True


def row_id() -> Mapped[int]:
    return mapped_column(Integer, primary_key=True, comment="The number of the row.")


def claim_key(*, primary_key: bool = False) -> Mapped[str]:
    return mapped_column(
        Text, ForeignKey("claim.id"), primary_key=primary_key, comment="The claim that states the row."
    )


class Project(Readable):
    __tablename__ = "project"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": "A project: a git repository, or a folder outside one, whose agent works on the atlas.",
        },
    )

    id: Mapped[str] = mapped_column(
        Text, primary_key=True, comment="The project id: the project folder name, '-' and a hash of the origin."
    )
    origin: Mapped[str] = mapped_column(Text, unique=True, comment="Normalized origin URL, or path.")


class DefaultGlossary(Readable):
    __tablename__ = "default_glossary"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": "The default glossary of each project: a concept without a glossary statement is in it.",
        },
    )

    project: Mapped[str] = mapped_column(Text, ForeignKey("project.id"), primary_key=True, comment="The project.")
    glossary: Mapped[str] = mapped_column(Text, comment="Key of the glossary.")


class Document(Readable):
    __tablename__ = "document"
    __table_args__ = (
        {"sqlite_strict": True, "comment": "Each revision of a document that a reading saw, with its text."},
    )

    document: Mapped[str] = mapped_column(
        Text,
        primary_key=True,
        comment="The document name: a home key, '/' and a relative path, a dataset key, or a staged name.",
    )
    revision: Mapped[str] = mapped_column(
        Text, primary_key=True, comment="The revision of the text, such as a hash of it."
    )
    text: Mapped[str] = mapped_column(Text, comment="Empty when gone.")
    about: Mapped[str] = mapped_column(Text, comment="Thing key.")
    reader: Mapped[str] = mapped_column(Text, comment="agent, or script when a script extracts all its claims.")
    kind: Mapped[str] = mapped_column(
        Text,
        comment="The kind of its source: catalog, code, document, transcript, rendering, or another kind as given.",
    )


class Claim(Readable):
    __tablename__ = "claim"
    __table_args__ = (
        Index("claim_document", "document", "revision"),
        ForeignKeyConstraint(["document", "revision"], ["document.document", "document.revision"]),
        {
            "sqlite_strict": True,
            "comment": "Every claim and its state. Keys look like 'field:crm/public/customer/email'. Times are UTC ISO 8601.",
        },
    )

    id: Mapped[str] = mapped_column(
        Text, primary_key=True, comment="The claim id: a hash of its statement and its evidence."
    )
    project: Mapped[str] = mapped_column(Text, ForeignKey("project.id"), comment="The project that recorded the claim.")
    kind: Mapped[str] = mapped_column(Text, comment="Statement kind.")
    # Null only inside the adding transaction.
    state: Mapped[str | None] = mapped_column(
        Text,
        comment=(
            "unverified, upheld, rejected, contested or stale. Stale: cites a revision other than the latest "
            "reading's, and that reading does not keep it, or the connection map differs from its rows in "
            "assumption, or it is inferred and a claim that it rests on is not in force or its latest inference "
            "mark withdraws it. Rejected is never stale."
        ),
    )
    producer_kind: Mapped[str] = mapped_column(Text, comment="'agent', 'person' or 'script'.")
    producer_name: Mapped[str] = mapped_column(
        Text, comment="The name of the agent, person or script that stated the claim."
    )
    evidence_kind: Mapped[str] = mapped_column(
        Text,
        comment="'passage', 'report' or 'inference'. A report and an inference have no document, revision or lines.",
    )
    document: Mapped[str | None] = mapped_column(
        Text, comment="The cited document of a passage. Null for a report or an inference."
    )
    revision: Mapped[str | None] = mapped_column(
        Text, comment="The cited revision of a passage. Null for a report or an inference."
    )
    first_line: Mapped[int | None] = mapped_column(
        Integer, comment="The first cited line of a passage, from 1. Null for a report or an inference."
    )
    last_line: Mapped[int | None] = mapped_column(
        Integer, comment="The last cited line of a passage. Null for a report or an inference."
    )
    recorded: Mapped[str] = mapped_column(Text, comment="When the claim was recorded, UTC ISO 8601.")
    record: Mapped[str] = mapped_column(Text, comment="The claim as JSON.")


class Mention(Readable):
    __tablename__ = "mention"
    __table_args__ = (
        Index("mention_key", "key"),
        {
            "sqlite_strict": True,
            "comment": "Each thing a claim is about, in any state. A declaration is about its thing.",
        },
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    key: Mapped[str] = mapped_column(Text, comment="The key of a thing that the claim is about.")


class Reading(Readable):
    __tablename__ = "reading"
    __table_args__ = (
        Index("reading_document", "document", "recorded"),
        ForeignKeyConstraint(["document", "revision"], ["document.document", "document.revision"]),
        {
            "sqlite_strict": True,
            "comment": "A revision of a document seen at a time. The latest reading sets the revision claims must cite.",
        },
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, comment="Orders readings with equal times.")
    project: Mapped[str] = mapped_column(Text, ForeignKey("project.id"), comment="The project that read the document.")
    document: Mapped[str] = mapped_column(Text, comment="The document name.")
    revision: Mapped[str] = mapped_column(Text, comment="The revision seen.")
    producer_name: Mapped[str] = mapped_column(Text, comment="The script or tool that read it.")
    recorded: Mapped[str] = mapped_column(Text, comment="When it was read, UTC ISO 8601.")
    readers: Mapped[str] = mapped_column(
        Text,
        comment="JSON object: the version of each reader of the revision, by reader name, such as atlas-extractor.",
    )


class Kept(Readable):
    __tablename__ = "kept"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": "A claim on an earlier revision that a reading of a later revision keeps, as the lines it cites did not change.",
        },
    )

    reading: Mapped[int] = mapped_column(
        Integer, ForeignKey("reading.id"), primary_key=True, comment="The reading that keeps the claim."
    )
    claim: Mapped[str] = mapped_column(
        Text,
        ForeignKey("claim.id"),
        primary_key=True,
        comment="A claim on an earlier revision that the reading found unchanged.",
    )


class RestsOn(Readable):
    __tablename__ = "rests_on"
    __table_args__ = (
        Index("rests_on_basis", "basis"),
        {
            "sqlite_strict": True,
            "comment": "Each claim that an inferred claim rests on. It leaves force when one of them does.",
        },
    )

    claim: Mapped[str] = mapped_column(Text, ForeignKey("claim.id"), primary_key=True, comment="The inferred claim.")
    basis: Mapped[str] = mapped_column(
        Text, ForeignKey("claim.id"), primary_key=True, comment="A claim that the inferred claim rests on."
    )


class InferenceMark(Base):
    __tablename__ = "inference_mark"
    __table_args__ = (
        Index("inference_mark_claim", "claim", "id"),
        {
            "sqlite_strict": True,
            "comment": (
                "When an inference run no longer stated an inferred claim and when one stated it again. While its "
                "latest mark is 'withdrawn', it stays stale."
            ),
        },
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, comment="Orders the marks of one claim.")
    claim: Mapped[str] = mapped_column(Text, ForeignKey("claim.id"), comment="The inferred claim.")
    mark: Mapped[str] = mapped_column(
        Text,
        comment=("'withdrawn': an inference run no longer states it. 'restated': an inference run stated it again."),
    )


class InferredIn(Base):
    __tablename__ = "inferred_in"
    __table_args__ = (
        Index("inferred_in_dataset", "dataset", "lease"),
        {
            "sqlite_strict": True,
            "comment": (
                "Each inferred claim that a run of an infer task stated, new or again. A later run of an infer task "
                "of the dataset withdraws what an earlier run stated and it does not state again."
            ),
        },
    )

    claim: Mapped[str] = mapped_column(
        Text, ForeignKey("claim.id"), primary_key=True, comment="An inferred claim that the run stated."
    )
    lease: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("lease.id"),
        primary_key=True,
        comment="The lease of the run. A reopened infer task keeps its id and gets a new lease.",
    )
    dataset: Mapped[str] = mapped_column(Text, comment="The key of the dataset of the infer task.")


class Verdict(Readable):
    __tablename__ = "verdict"
    __table_args__ = ({"sqlite_strict": True, "comment": "A judgment on a claim."},)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, comment="Orders verdicts with equal times.")
    claim: Mapped[str] = mapped_column(Text, ForeignKey("claim.id"), comment="The judged claim.")
    outcome: Mapped[str] = mapped_column(Text, comment="'upheld' or 'rejected'.")
    producer_kind: Mapped[str] = mapped_column(Text, comment="'agent', 'person' or 'script'.")
    producer_name: Mapped[str] = mapped_column(Text, comment="The name of the agent, person or script that judged.")
    recorded: Mapped[str] = mapped_column(Text, comment="When the verdict was recorded, UTC ISO 8601.")
    record: Mapped[str] = mapped_column(Text, comment="The whole verdict as JSON.")


class Thing(Readable):
    __tablename__ = "thing"
    __table_args__ = (
        Index("thing_container", "container"),
        {
            "sqlite_strict": True,
            "comment": "A declared thing. This table and those below hold claims neither rejected nor stale.",
        },
    )

    key: Mapped[str] = mapped_column(
        Text, primary_key=True, comment="The thing key: its kind, ':' and its path of names."
    )
    kind: Mapped[str] = mapped_column(
        Text, comment="The kind of the thing: system, codebase, dataset, field, concept, open_element and others."
    )
    container: Mapped[str | None] = mapped_column(
        Text,
        comment=(
            "Key of the thing to declare first: the holding system, codebase, namespace, dataset or glossary, or the "
            "system a system is part of. A dataset's namespaces are the leading names of its key path."
        ),
    )
    name: Mapped[str] = mapped_column(Text, comment="Last name of the key.")
    claim: Mapped[str] = mapped_column(Text, ForeignKey("claim.id"), comment="The declaration in force.")


class Name(Readable):
    __tablename__ = "name"
    __table_args__ = (
        {"sqlite_strict": True, "comment": "A name a claim gives the subject, besides its key's last name."},
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    subject: Mapped[str] = mapped_column(Text, comment="The key of the thing named.")
    name: Mapped[str] = mapped_column(Text, comment="The name as written.")


class Description(Readable):
    __tablename__ = "description"
    __table_args__ = ({"sqlite_strict": True, "comment": "A description of the subject."},)

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    subject: Mapped[str] = mapped_column(Text, comment="The key of the thing described.")
    text: Mapped[str] = mapped_column(Text, comment="The description.")


class Derivation(Readable):
    __tablename__ = "derivation"
    __table_args__ = (
        Index("derivation_target", "target"),
        Index("derivation_source", "source"),
        {"sqlite_strict": True, "comment": "The target gets data from the source."},
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    target: Mapped[str] = mapped_column(Text, comment="The key of the dataset or field that gets the data.")
    source: Mapped[str] = mapped_column(Text, comment="The key of the dataset or field that gives the data.")
    transformation: Mapped[str] = mapped_column(Text, comment="A known transformation, or another one as written.")
    direct: Mapped[int] = mapped_column(
        Integer,
        comment=(
            "1 where the source supplies the value (identity, transformation, aggregation). "
            "0 where it only selects rows or values (join, filter, others), and for another transformation."
        ),
    )
    process: Mapped[str | None] = mapped_column(Text, comment="The process that does it.")
    expression: Mapped[str | None] = mapped_column(Text, comment="Source text that computes the target.")


class Access(Readable):
    __tablename__ = "access"
    __table_args__ = (
        Index("access_asset", "asset"),
        {"sqlite_strict": True, "comment": "The process reads or writes the asset (dataset or field)."},
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    process: Mapped[str] = mapped_column(Text, comment="The process key.")
    asset: Mapped[str] = mapped_column(Text, comment="The key of the dataset or field.")
    mode: Mapped[str] = mapped_column(Text, comment="'read' or 'write'.")


class Meaning(Readable):
    __tablename__ = "meaning"
    __table_args__ = (
        Index("meaning_concept", "concept"),
        {"sqlite_strict": True, "comment": "The asset stores the concept."},
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    asset: Mapped[str] = mapped_column(Text, comment="The key of the dataset or field.")
    concept: Mapped[str] = mapped_column(Text, comment="The concept key.")
    match: Mapped[str] = mapped_column(Text, comment="exact, narrower, broader or related.")
    restriction: Mapped[str | None] = mapped_column(Text, comment="For narrower: the condition that selects the part.")


class ConceptRelation(Readable):
    __tablename__ = "concept_relation"
    __table_args__ = ({"sqlite_strict": True, "comment": "A relation between two concepts."},)

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    subject: Mapped[str] = mapped_column(Text, comment="The concept key that the relation reads from.")
    relation: Mapped[str] = mapped_column(
        Text,
        comment=(
            "Reads subject <relation> other: related_to, synonym, antonym, preferred_term (use subject, not other), "
            "replacement (subject replaces other), translation (subject is other in another language), "
            "narrower_than (subject is a kind of other, the parent concept), valid_value (subject is a value of "
            "other), attribute_of (subject is a property of other), same_as (subject is merged into other, a merge), or another "
            "kind as written."
        ),
    )
    other: Mapped[str] = mapped_column(Text, comment="The other concept key.")


class Glossary(Readable):
    __tablename__ = "glossary"
    __table_args__ = ({"sqlite_strict": True, "comment": "The name that a glossary declaration gives."},)

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    glossary: Mapped[str] = mapped_column(Text, comment="The glossary key.")
    name: Mapped[str] = mapped_column(Text, comment="The name of the glossary.")


class Category(Readable):
    __tablename__ = "category"
    __table_args__ = (
        Index("category_glossary", "glossary"),
        {"sqlite_strict": True, "comment": "A category of terms, as a category declaration gives it."},
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    category: Mapped[str] = mapped_column(Text, comment="The category key.")
    glossary: Mapped[str] = mapped_column(Text, comment="The glossary that holds the category.")
    name: Mapped[str] = mapped_column(Text, comment="The name of the category.")
    parent: Mapped[str | None] = mapped_column(Text, comment="The category that holds it, in the same glossary.")


class ConceptGlossary(Readable):
    __tablename__ = "concept_glossary"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": "The glossary of a concept. A concept without a row is in the default glossary of its project.",
        },
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    concept: Mapped[str] = mapped_column(Text, comment="The concept key.")
    glossary: Mapped[str] = mapped_column(Text, comment="The glossary key.")


class ConceptCategory(Readable):
    __tablename__ = "concept_category"
    __table_args__ = (
        Index("concept_category_category", "category"),
        {"sqlite_strict": True, "comment": "A concept is in a category of its glossary."},
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    concept: Mapped[str] = mapped_column(Text, comment="The concept key.")
    category: Mapped[str] = mapped_column(Text, comment="The category key.")


class Abbreviation(Readable):
    __tablename__ = "abbreviation"
    __table_args__ = ({"sqlite_strict": True, "comment": "The short form of the name of a concept."},)

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    concept: Mapped[str] = mapped_column(Text, comment="The concept key.")
    text: Mapped[str] = mapped_column(Text, comment="The short form.")


class Usage(Readable):
    __tablename__ = "usage"
    __table_args__ = ({"sqlite_strict": True, "comment": "How a concept is used."},)

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    concept: Mapped[str] = mapped_column(Text, comment="The concept key.")
    text: Mapped[str] = mapped_column(Text, comment="How it is used, as written.")


class SystemKind(Readable):
    __tablename__ = "system_kind"
    __table_args__ = ({"sqlite_strict": True, "comment": "The kind of a system. A system without a row has no kind."},)

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    system: Mapped[str] = mapped_column(Text, comment="The system key.")
    system_kind: Mapped[str] = mapped_column(
        Text,
        comment="relational_database, file_store, message_stream, interface, application, or another kind as written.",
    )
    product: Mapped[str | None] = mapped_column(Text, comment="The database product or platform, as the source says.")


class Owner(Readable):
    __tablename__ = "owner"
    __table_args__ = (
        {"sqlite_strict": True, "comment": "Who owns a system, dataset or codebase, as the source says."},
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    subject: Mapped[str] = mapped_column(Text, comment="The key of the system, dataset or codebase.")
    text: Mapped[str] = mapped_column(Text, comment="Who owns it, as written.")


class Person(Readable):
    __tablename__ = "person"
    __table_args__ = (
        {"sqlite_strict": True, "comment": "The name of a declared person, as the source or the user gives it."},
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    person: Mapped[str] = mapped_column(Text, comment="person:<name>.")
    name: Mapped[str] = mapped_column(Text, comment="The name as written.")


class PersonRole(Readable):
    __tablename__ = "person_role"
    __table_args__ = ({"sqlite_strict": True, "comment": "The role of a person, as the user or the source gives it."},)

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    person: Mapped[str] = mapped_column(Text, comment="person:<name>.")
    role: Mapped[str] = mapped_column(Text, comment="The role as written.")


class Authority(Readable):
    __tablename__ = "authority"
    __table_args__ = (
        {"sqlite_strict": True, "comment": "The authority of a person that the user stated. Without a row: unknown."},
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    person: Mapped[str] = mapped_column(Text, comment="person:<name>.")
    authority: Mapped[str] = mapped_column(Text, comment="authoritative, informed or unknown.")


class Speaker(Readable):
    __tablename__ = "speaker"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": "The person who says the passage of a claim, as its reader named them. The latest accepted "
            "submission of a claim decides its row.",
        },
    )

    claim: Mapped[str] = claim_key(primary_key=True)
    person: Mapped[str] = mapped_column(Text, comment="person:<name>: who says the passage.")


class PrimaryKey(Readable):
    __tablename__ = "primary_key"
    __table_args__ = (
        Index("primary_key_dataset", "dataset"),
        {"sqlite_strict": True, "comment": "One field of the primary key of a dataset, one row per field."},
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    dataset: Mapped[str] = mapped_column(Text, comment="The dataset key.")
    position: Mapped[int] = mapped_column(Integer, comment="The place of the field in the key, from 1.")
    field: Mapped[str] = mapped_column(Text, comment="The field key.")


class ForeignKeyPair(Readable):
    __tablename__ = "foreign_key"
    __table_args__ = (
        Index("foreign_key_dataset", "dataset"),
        Index("foreign_key_referenced_dataset", "referenced_dataset"),
        {
            "sqlite_strict": True,
            "comment": "One pair of fields of a foreign key: the field of the dataset refers to the referenced field.",
        },
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    dataset: Mapped[str] = mapped_column(Text, comment="The dataset that holds the key.")
    referenced_dataset: Mapped[str] = mapped_column(Text, comment="The dataset that the key refers to.")
    name: Mapped[str | None] = mapped_column(Text, comment="The constraint name.")
    position: Mapped[int] = mapped_column(Integer, comment="The place of the pair in the key, from 1.")
    field: Mapped[str] = mapped_column(Text, comment="The field of the dataset that holds the key.")
    referenced_field: Mapped[str] = mapped_column(Text, comment="The field that it refers to.")


class DatasetIndex(Readable):
    __tablename__ = "dataset_index"
    __table_args__ = (
        Index("dataset_index_dataset", "dataset"),
        {"sqlite_strict": True, "comment": "One field of an index of a dataset, one row per field."},
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    dataset: Mapped[str] = mapped_column(Text, comment="The dataset key.")
    name: Mapped[str] = mapped_column(Text, comment="The index name.")
    is_unique: Mapped[int] = mapped_column(Integer, comment="1 for a unique index, else 0.")
    position: Mapped[int] = mapped_column(Integer, comment="The place of the field in the index, from 1.")
    field: Mapped[str] = mapped_column(Text, comment="The field key.")


class Classification(Readable):
    __tablename__ = "classification"
    __table_args__ = ({"sqlite_strict": True, "comment": "The name and description of a declared classification."},)

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    classification: Mapped[str] = mapped_column(Text, comment="The classification key.")
    name: Mapped[str] = mapped_column(Text, comment="The name of the classification.")
    description: Mapped[str] = mapped_column(Text, comment="What the classification means.")


class ClassificationAssignment(Readable):
    __tablename__ = "classification_assignment"
    __table_args__ = (
        Index("classification_assignment_target", "target"),
        {"sqlite_strict": True, "comment": "A classification on a concept, system, namespace, dataset or field."},
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    classification: Mapped[str] = mapped_column(Text, comment="The classification key.")
    target: Mapped[str] = mapped_column(Text, comment="The key of the concept, system, namespace, dataset or field.")
    propagate: Mapped[int] = mapped_column(Integer, comment="1 when Atlas passes it to derived assets, else 0.")


class Relationship(Readable):
    __tablename__ = "relationship"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": "Records match where each left field equals the right field at its relationship_field position.",
        },
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    left_dataset: Mapped[str] = mapped_column(Text, comment="The key of the left dataset.")
    right_dataset: Mapped[str] = mapped_column(Text, comment="The key of the right dataset.")
    cardinality: Mapped[str] = mapped_column(Text, comment="Left records to right records.")


class RelationshipField(Readable):
    __tablename__ = "relationship_field"
    __table_args__ = ({"sqlite_strict": True, "comment": "One pair of matching fields of a relationship."},)

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    position: Mapped[int] = mapped_column(Integer, comment="The place of the pair in the relationship, from 1.")
    left_field: Mapped[str] = mapped_column(Text, comment="The key of the field of the left dataset.")
    right_field: Mapped[str] = mapped_column(Text, comment="The key of the field of the right dataset.")


class RuleScope(Readable):
    __tablename__ = "rule_scope"
    __table_args__ = (
        Index("rule_scope_scope", "scope"),
        {"sqlite_strict": True, "comment": "A rule and a thing that it applies to."},
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    rule: Mapped[str] = mapped_column(Text, comment="The rule key.")
    scope: Mapped[str] = mapped_column(Text, comment="The key of the thing that the rule applies to.")
    status: Mapped[str] = mapped_column(
        Text,
        comment="'required': readers must apply the rule. 'holds': the data satisfies it.",
    )
    having_field: Mapped[str | None] = mapped_column(
        Text, comment="Limits a system scope to its datasets with a field of this name."
    )


class Formula(Readable):
    __tablename__ = "formula"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": "The concept, computed by the expression from the formula_input fields.",
        },
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    concept: Mapped[str] = mapped_column(Text, comment="The concept key.")
    expression: Mapped[str] = mapped_column(Text, comment="The expression as the source writes it.")


class FormulaInput(Readable):
    __tablename__ = "formula_input"
    __table_args__ = ({"sqlite_strict": True, "comment": "A field that a formula reads."},)

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    field: Mapped[str] = mapped_column(
        Text, comment="The key of the field, or of an open element that the formula reads, such as a routine parameter."
    )


class Gap(Readable):
    __tablename__ = "gap"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": "A statement of the subject known to be missing.",
        },
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    subject: Mapped[str] = mapped_column(Text, comment="The key of the thing whose statement is missing.")
    missing: Mapped[str] = mapped_column(Text, comment="derivation, access or meaning.")
    cause: Mapped[str] = mapped_column(
        Text,
        comment="Why the statement is missing: source_unavailable, decided_at_run_time, not_parsed, unknown_connection, "
        "or another cause as written.",
    )


class OpenField(Readable):
    __tablename__ = "open_field"
    __table_args__ = (
        Index("open_field_element", "element"),
        {
            "sqlite_strict": True,
            "comment": "A value of a field that no known statement holds, one per field of an element.",
        },
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    element: Mapped[str] = mapped_column(Text, comment="The key of the element, of a known or an open kind.")
    field: Mapped[str] = mapped_column(Text, comment="The field name as written.")
    value: Mapped[str] = mapped_column(Text, comment="The value as written.")


class OpenRelation(Readable):
    __tablename__ = "open_relation"
    __table_args__ = (
        Index("open_relation_subject", "subject"),
        Index("open_relation_other", "other"),
        {"sqlite_strict": True, "comment": "The subject relates to the other by a kind that no known statement fits."},
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    subject: Mapped[str] = mapped_column(Text, comment="The key of the element that the relation reads from.")
    relation: Mapped[str] = mapped_column(Text, comment="The kind name of the relation as written.")
    other: Mapped[str] = mapped_column(Text, comment="The key of the other element.")
    description: Mapped[str | None] = mapped_column(Text, comment="What the source says of the relation.")


class SameAs(Readable):
    __tablename__ = "same_as"
    __table_args__ = (
        Index("same_as_merged", "merged"),
        Index("same_as_kept", "kept"),
        {
            "sqlite_strict": True,
            "comment": (
                "Two elements are one element: a merge. Each statement about the merged element counts for the kept "
                "element. The lookups and the export choose the kept element of each group of merges."
            ),
        },
    )

    id: Mapped[int] = row_id()
    claim: Mapped[str] = claim_key()
    merged: Mapped[str] = mapped_column(Text, comment="The key of the element that the statement merges.")
    kept: Mapped[str] = mapped_column(Text, comment="The key of the element that the statement keeps.")


class Task(Base):
    __tablename__ = "task"
    __table_args__ = (
        UniqueConstraint("document", "revision", "first_line", "last_line", "kind"),
        ForeignKeyConstraint(["document", "revision"], ["document.document", "document.revision"]),
        Index("task_by_kind_state", "kind", "state"),
        Index("task_by_batch", "batch", "kind", "position"),
        {"comment": "A unit of source: waiting, held by an agent, or ended."},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, comment="The task id.")
    kind: Mapped[str] = mapped_column(Text, comment="'extract', 'review' or 'infer'.")
    document: Mapped[str] = mapped_column(Text, comment="The document of the unit.")
    revision: Mapped[str] = mapped_column(Text, comment="The revision of the unit. Worker and verifier read this text.")
    first_line: Mapped[int] = mapped_column(Integer, comment="The first line of the unit, from 1.")
    last_line: Mapped[int] = mapped_column(Integer, comment="The last line of the unit.")
    batch: Mapped[str] = mapped_column(Text, comment="One agent per batch.")
    position: Mapped[int] = mapped_column(Integer, comment="Order in the batch.")
    state: Mapped[str] = mapped_column(Text, comment="pending, claimed, judging, done, failed or superseded.")
    lease: Mapped[int | None] = mapped_column(Integer, comment="The latest lease. Older leases cannot submit.")
    worker_name: Mapped[str | None] = mapped_column(
        Text, comment="Agent of the latest lease. Kept when done, so that agent never reviews the unit."
    )
    worker_model: Mapped[str | None] = mapped_column(Text, comment="Model of the agent of the latest lease.")
    leased_at: Mapped[int | None] = mapped_column(
        Integer,
        comment="Lease start, in whole microseconds since the epoch, so stored and read times compare equal.",
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, comment="Refused submissions.")
    retries: Mapped[int] = mapped_column(
        Integer,
        server_default="0",
        comment="Times another agent took the task again after it failed. An extract task gets one.",
    )
    problems: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True), comment="Problems of the latest refused submission. The refusal table keeps each."
    )
    to_judge: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True), comment="Claim ids a judging verifier must judge."
    )
    accepted: Mapped[list[dict[str, object]] | None] = mapped_column(
        JSON(none_as_null=True),
        comment="Claims of the findings accepted so far. A review compares them once no finding is left to correct.",
    )
    reasoner: Mapped[int | None] = mapped_column(Integer, comment="The reasoner version that planned an infer task.")


class Lease(Base):
    __tablename__ = "lease"
    __table_args__ = (
        {
            "comment": "One worker's hold on a task. Its id is the lease id, never used again.",
            "sqlite_autoincrement": True,
        },
    )

    id: Mapped[int] = row_id()
    task: Mapped[int] = mapped_column(Integer, ForeignKey("task.id"), comment="The task that the lease holds.")


class Refusal(Base):
    __tablename__ = "refusal"
    __table_args__ = (
        Index("refusal_by_task", "task", "id"),
        {
            "comment": "One refused submission of a task, kept after the task is retried. The latest is last.",
            "sqlite_autoincrement": True,
        },
    )

    id: Mapped[int] = row_id()
    task: Mapped[int] = mapped_column(Integer, ForeignKey("task.id"), comment="The task.")
    lease: Mapped[int] = mapped_column(Integer, comment="The lease the refused submission came under.")
    attempt: Mapped[int] = mapped_column(Integer, comment="The task's refused submissions so far, this one counted.")
    worker_name: Mapped[str] = mapped_column(Text, comment="The agent that submitted.")
    worker_model: Mapped[str] = mapped_column(Text, comment="The model of that agent.")
    problems: Mapped[list[str]] = mapped_column(JSON, comment="Why the submission was refused.")


class SourceMatch(Base):
    __tablename__ = "source_match"
    __table_args__ = (
        {"comment": "A document a source plan pattern of the home found. A later plan that misses it marks it gone."},
    )

    home: Mapped[str] = mapped_column(Text, primary_key=True, comment="The key of the system or codebase.")
    pattern: Mapped[str] = mapped_column(Text, primary_key=True, comment="The glob pattern of the source plan.")
    document: Mapped[str] = mapped_column(Text, primary_key=True, comment="The document name that the pattern found.")


class Tracked(Base):
    __tablename__ = "tracked"
    __table_args__ = ({"comment": "A repository or system that the owner asked the atlas to track."},)

    project: Mapped[str] = mapped_column(
        Text, ForeignKey("project.id"), primary_key=True, comment="The project that tracks it."
    )
    key: Mapped[str] = mapped_column(
        Text,
        primary_key=True,
        comment="codebase:<name>, system:<name>, documents:<name> or transcript:<name>.",
    )
    kind: Mapped[str] = mapped_column(
        Text, comment="The kind of the source: catalog, code, document, transcript, or another kind as given."
    )
    root: Mapped[str | None] = mapped_column(Text, comment="Absolute path of the directory of a codebase.")
    path: Mapped[str | None] = mapped_column(
        Text, comment="Absolute path of the file or folder of a document source, or of the file of a transcript."
    )
    catalog_path: Mapped[str | None] = mapped_column(
        Text, comment="Absolute path of the catalog rows file of a system, imported at build time."
    )
    patterns: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True), comment="Glob patterns of the files of a codebase, relative to its root."
    )
    owner: Mapped[str | None] = mapped_column(
        Text, comment="Who is responsible for it: a person, a team or any text. Null when not given."
    )
    scopes: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True),
        comment="The parts of a system in use, each the first names of its dataset paths joined by '/'. Null: all.",
    )
    added: Mapped[str] = mapped_column(Text, comment="When it was tracked, UTC ISO 8601.")
    untracked: Mapped[str | None] = mapped_column(Text, comment="Null while tracked.")


class Coverage(Readable):
    __tablename__ = "coverage"
    __table_args__ = (
        {
            "comment": "Each part of a tracked source at its latest read: read, skipped with a reason, or failed "
            "with a reason."
        },
    )

    project: Mapped[str] = mapped_column(
        Text, ForeignKey("project.id"), primary_key=True, comment="The project that tracks the source."
    )
    source: Mapped[str] = mapped_column(Text, primary_key=True, comment="The key of the tracked source.")
    part: Mapped[str] = mapped_column(
        Text,
        primary_key=True,
        comment="A document name, or the key of the source, '/' and the relative path of a folder ending in '/'.",
    )
    status: Mapped[str] = mapped_column(Text, comment="read, skipped or failed.")
    reason: Mapped[str | None] = mapped_column(Text, comment="Why it was skipped or failed. Null when read.")


class Connection(Base):
    __tablename__ = "connection"
    __table_args__ = (
        {
            "comment": "An identifier that the code of every repo of the project uses for a connection, and the "
            "system it reaches."
        },
    )

    project: Mapped[str] = mapped_column(
        Text, ForeignKey("project.id"), primary_key=True, comment="The project of the map."
    )
    identifier: Mapped[str] = mapped_column(
        Text, primary_key=True, comment="As the code spells it: a variable, a setting, a profile or any other name."
    )
    system: Mapped[str] = mapped_column(Text, comment="system:<name>.")
    scope: Mapped[str | None] = mapped_column(
        Text, comment="The first names of the paths of the datasets it reaches, joined by '/'. Null: not known."
    )
    note: Mapped[str | None] = mapped_column(Text, comment="How it was resolved: a file and line, or the user's words.")
    written: Mapped[str] = mapped_column(Text, comment="When the entry was written, UTC ISO 8601.")


class CodebaseConnection(Base):
    __tablename__ = "codebase_connection"
    __table_args__ = (
        {
            "comment": "An identifier that the code of one repo uses for a connection, and the system it reaches. "
            "In that repo it replaces the connection of the same identifier."
        },
    )

    project: Mapped[str] = mapped_column(
        Text, ForeignKey("project.id"), primary_key=True, comment="The project of the map."
    )
    codebase: Mapped[str] = mapped_column(Text, primary_key=True, comment="codebase:<name>.")
    identifier: Mapped[str] = mapped_column(
        Text,
        primary_key=True,
        comment="As the code spells it: a variable, a setting, a profile or any other name. Empty: the system of "
        "the repo, which a unit that names no connection runs on.",
    )
    system: Mapped[str] = mapped_column(Text, comment="system:<name>.")
    scope: Mapped[str | None] = mapped_column(
        Text, comment="The first names of the paths of the datasets it reaches, joined by '/'. Null: not known."
    )
    note: Mapped[str | None] = mapped_column(Text, comment="How it was resolved: a file and line, or the user's words.")
    written: Mapped[str] = mapped_column(Text, comment="When the entry was written, UTC ISO 8601.")


class Assumption(Base):
    __tablename__ = "assumption"
    __table_args__ = (
        {
            "comment": (
                "What a claim took from the connection map. The claim is stale while the map says otherwise "
                "of the identifier."
            )
        },
    )

    claim: Mapped[str] = mapped_column(
        Text, ForeignKey("claim.id"), primary_key=True, comment="The claim that took it."
    )
    identifier: Mapped[str] = mapped_column(
        Text, primary_key=True, comment="A connection identifier, as in code. Empty: the system of the repo."
    )
    system: Mapped[str | None] = mapped_column(Text, comment="The system it reached. Null: it was not mapped.")
    scope: Mapped[str | None] = mapped_column(Text, comment="The scope of the connection then.")
    source_scopes: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True), comment="The scopes of the system then."
    )


class FileSummary(Base):
    __tablename__ = "file_summary"
    __table_args__ = (
        {"comment": "A small model's one-line summary of a file of a tracked repo, kept across sessions."},
    )

    key: Mapped[str] = mapped_column(Text, primary_key=True, comment="codebase:<name>.")
    path: Mapped[str] = mapped_column(Text, primary_key=True, comment="Relative to the root of the codebase.")
    digest: Mapped[str] = mapped_column(Text, comment="SHA-256 of the file's bytes when it was summarized.")
    summary: Mapped[str] = mapped_column(Text, comment="The summary text.")
    written: Mapped[str] = mapped_column(Text, comment="When it was written, UTC ISO 8601.")


class Build(Base):
    __tablename__ = "build"
    __table_args__ = (
        Index("build_project", "project", "id"),
        {
            "sqlite_strict": True,
            "comment": "A build of a project, as its report saw it. Its window is the time after since up to until.",
        },
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, comment="Increases with each build of the store.")
    project: Mapped[str] = mapped_column(Text, ForeignKey("project.id"), comment="The project of the build.")
    since: Mapped[str | None] = mapped_column(
        Text,
        comment="The end of the window of the build before, UTC ISO 8601. Null for the first build of the project: "
        "its window starts with the first claim.",
    )
    until: Mapped[str] = mapped_column(Text, comment="The time of the report that recorded the build, UTC ISO 8601.")


class SchemaDescription(Base):
    __tablename__ = "schema_description"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": "Each table, view and column of the store in plain words, so that any SQLite client can read "
            "the store without the code of the server. The schema version is in alembic_version.",
        },
    )

    table_name: Mapped[str] = mapped_column(Text, primary_key=True, comment="The table or view.")
    column_name: Mapped[str] = mapped_column(
        Text, primary_key=True, comment="The column. Empty: the row describes the table or view itself."
    )
    description: Mapped[str] = mapped_column(Text, comment="What the table, view or column holds.")


class EarlierKey(Readable):
    __tablename__ = "earlier_key"
    __table_args__ = (
        {
            "sqlite_strict": True,
            "comment": "Each key of a kind that holds a bare name, as the store held it when this table was made. No "
            "later write adds a row. A store that the current version made holds none.",
        },
    )

    key: Mapped[str] = mapped_column(Text, primary_key=True, comment="A thing key as the earlier version wrote it.")


def readable_tables() -> list[Table]:
    """FK order."""
    readable = {mapper.local_table for mapper in Base.registry.mappers if issubclass(mapper.class_, Readable)}
    return [table for table in Base.metadata.sorted_tables if table in readable]


def describe_tables(tables: Iterable[Table]) -> list[TableDescription]:
    """Tables with columns."""
    return [
        TableDescription(
            name=table.name,
            comment=table.comment,
            columns=tuple(ColumnDescription(name=column.name, comment=column.comment) for column in table.columns),
        )
        for table in tables
    ]


@dataclass(frozen=True)
class SchemaLine:
    """A row of `schema_description`."""

    table_name: str
    column_name: str
    description: str


def describe_schema() -> list[SchemaLine]:
    """
    One row for each table and view of the store, then one for each of its columns, from the comments of this
    module. Raises ValueError for a table or column without a comment.
    """
    rows: list[SchemaLine] = []
    for table in describe_tables([*Base.metadata.sorted_tables, rule_in_scope, alembic_version]):
        for column, comment in [("", table.comment), *((column.name, column.comment) for column in table.columns)]:
            if not comment:
                raise ValueError(f"{table.name} {column or '(the table)'} has no comment: describe it in orm.py")
            rows.append(SchemaLine(table_name=table.name, column_name=column, description=comment))
    return rows
