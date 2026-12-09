import hashlib
import json
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum, nonmember
from typing import Annotated, Literal, Self, assert_never

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    PositiveInt,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from agent_skills_mcp.atlas.base import AtlasRecord, ClaimId, OpenList, OtherName, ParsedClaimId, StoredRecord, Text
from agent_skills_mcp.atlas.refs import key_of
from agent_skills_mcp.atlas.statements import (
    AnyStatement,
    Statement,
    comparison_key,
    container_declaration,
    declared_by,
    path_containers,
)
from agent_skills_mcp.atlas.units import ReaderVersion, SourceUnit, document_revision

type Evidence = Annotated[Passage | Report | Inference, Field(discriminator="kind")]
type Producer = Annotated[Script | Agent | Person, Field(discriminator="kind")]
type Verdict = Annotated[Upheld | Rejected, Field(discriminator="outcome")]


class Method(StrEnum):
    """How the producer of a verdict found the claim correct."""

    reproduced = "reproduced"
    """The verifier stated the same statement before it saw the claim."""
    stated = "stated"
    """The cited lines state the claim."""
    implied = "implied"
    """The cited lines state the claim only together with other lines of the unit."""


class Reason(StrEnum):
    """
    not_stated: unit does not say it. wrong_thing: says it of another thing. wrong_detail: right thing, wrong detail.
    """

    not_stated = "not_stated"
    wrong_thing = "wrong_thing"
    wrong_detail = "wrong_detail"


class State(StrEnum):
    """What the verdicts on a claim add up to."""

    unverified = "unverified"
    upheld = "upheld"
    rejected = "rejected"
    contested = "contested"
    stale = "stale"

    in_force_values = nonmember(frozenset({unverified, upheld, contested}))
    """State values in force, for SQL."""

    precedence = nonmember((upheld, unverified, contested, stale))
    """The order of the single-value choice. A rejected claim does not compete."""

    @property
    def in_force(self) -> bool:
        return self in State.in_force_values


class Passage(AtlasRecord):
    """Lines of text that a verifier can open again."""

    kind: Literal["passage"]
    document: Text
    revision: Text = Field(description="A commit or content hash that fixes the text of the document.")
    first_line: PositiveInt
    last_line: PositiveInt
    quote: Text = Field(description="Text copied from the cited lines that shows the statement.")

    @model_validator(mode="after")
    def check_line_order(self) -> Self:
        if self.last_line < self.first_line:
            raise ValueError("last_line must not be before first_line")
        return self


class Report(AtlasRecord):
    """What a person or a tool reported. A verifier cannot open it again."""

    kind: Literal["report"]
    origin: Text = Field(description="Who or what reported it.")
    content: Text = Field(description="What it reported, in its own words.")


class InferenceMethod(StrEnum):
    """
    key_name: a field is named as the single field of the primary key of another dataset of its system.
    key_name_ending: a field name ends with the words of the name of the single field of the primary key of another
    dataset of its system.
    index_name: a field is the single field of an index whose name marks a foreign key, and its name holds the name
    of another dataset of its system.
    names_and_use: the names, the data types, the joins and the use of a thing show the statement.
    source_trace: processes and documents show where the data of a dataset whose trace stops comes from.
    """

    key_name = "key_name"
    key_name_ending = "key_name_ending"
    index_name = "index_name"
    names_and_use = "names_and_use"
    source_trace = "source_trace"


type InferenceMethodName = Annotated[InferenceMethod | OtherName, OpenList(InferenceMethod)]


class Inference(AtlasRecord):
    """A statement that other claims show. A verifier checks it by the claims that it rests on."""

    kind: Literal["inference"]
    rests_on: tuple[ParsedClaimId, ...] = Field(
        min_length=1, description="The ids of the claims that the statement rests on, each once."
    )
    method: InferenceMethodName
    reason: Text = Field(description="In a few plain words, why these claims show the statement.")

    @field_validator("rests_on", mode="after")
    @classmethod
    def in_claim_order(cls, rests_on: tuple[ClaimId, ...]) -> tuple[ClaimId, ...]:
        """One order for one set of claims, so that one inference has one id."""
        if len(set(rests_on)) < len(rests_on):
            raise ValueError("a claim must not repeat in rests_on")
        return tuple(sorted(rests_on))


class Script(AtlasRecord):
    kind: Literal["script"]
    name: Text


class Agent(AtlasRecord):
    kind: Literal["agent"]
    name: Text
    model: Text


class Person(AtlasRecord):
    kind: Literal["person"]
    name: Text


class Claim(AtlasRecord):
    """Statement with evidence. Immutable."""

    id: ParsedClaimId
    statement: Statement
    evidence: Evidence
    producer: Producer
    recorded: AwareDatetime

    @classmethod
    def record(
        cls,
        statement: AnyStatement,
        evidence: Evidence,
        producer: Producer,
        recorded: AwareDatetime,
    ) -> Self:
        return cls(
            id=compute_claim_id(statement, evidence),
            statement=statement,
            evidence=evidence,
            producer=producer,
            recorded=recorded,
        )

    @model_validator(mode="after")
    def check_id(self) -> Self:
        expected = compute_claim_id(self.statement, self.evidence)
        if self.id != expected:
            raise ValueError(f"id must be {expected}, the hash of the statement and evidence")
        return self


@dataclass(frozen=True)
class UnrecognizedFinding:
    """
    A claim accepted beside a refusal of a waiting task that this code does not parse, such as one that a newer
    version stored. It is kept as stored while the task waits, and takes no part in the comparison of a review.
    """

    record: dict[str, JsonValue]


def accepted_claim(entry: dict[str, JsonValue]) -> Claim | UnrecognizedFinding:
    """An entry of the claims accepted so far for a task: the claim it holds, or an unrecognized finding."""
    try:
        return Claim.model_validate(entry, context=StoredRecord())
    except ValidationError:
        return UnrecognizedFinding(entry)


class Upheld(AtlasRecord):
    outcome: Literal["upheld"]
    claim: ParsedClaimId
    producer: Producer
    recorded: AwareDatetime
    method: Method


class Rejected(AtlasRecord):
    outcome: Literal["rejected"]
    claim: ParsedClaimId
    producer: Producer
    recorded: AwareDatetime
    reason: Reason
    replacement: ParsedClaimId | None = Field(default=None, description="The claim that states the fact correctly.")

    @model_validator(mode="after")
    def check_replacement(self) -> Self:
        if self.replacement == self.claim:
            raise ValueError("a claim cannot replace itself")
        return self


@dataclass(frozen=True)
class UnrecognizedVerdict:
    """
    A stored verdict that this code does not recognize, such as one with a method or a reason that a newer version
    wrote. It keeps the claim of the verdict row and the record as written. It takes no part in the choice of a
    value.
    """

    claim: str
    record: str


type StoredVerdict = Upheld | Rejected | UnrecognizedVerdict


def stored_verdict(claim_id: str, record: str) -> StoredVerdict:
    """A verdict row of the store: the verdict that its record holds, or an unrecognized verdict."""
    try:
        return TypeAdapter[Upheld | Rejected](Verdict).validate_json(record, context=StoredRecord())
    except ValidationError:
        return UnrecognizedVerdict(claim_id, record)


class Reading(AtlasRecord):
    """A document seen at one revision."""

    document: Text
    revision: Text
    producer: Script
    recorded: AwareDatetime
    kept: tuple[ParsedClaimId, ...] = Field(
        default=(),
        description=(
            "The claims of the document, citing another revision, that were in force and whose quote this "
            "revision still holds. They keep their state."
        ),
    )
    readers: tuple[ReaderVersion, ...] = Field(
        min_length=1, description="The version of each reader of the revision when it was seen."
    )


@dataclass(frozen=True)
class Found:
    """A held claim and its state."""

    claim: Claim
    state: State


@dataclass(frozen=True)
class UnrecognizedClaim:
    """
    A stored claim that this code does not recognize, such as one that a newer version wrote: its record does not
    parse, or its state is not a state that this code knows. It keeps the kind name, the record and the state of
    the claim row as written.
    """

    id: str
    kind: str
    record: str
    state: str | None


def stored_claim(claim_id: str, kind: str, record: str, state: str | None) -> Found | UnrecognizedClaim:
    """A claim row of the store: the claim that its record holds with its state, or an unrecognized claim."""
    try:
        claim = Claim.model_validate_json(record, context=StoredRecord())
    except ValidationError:
        return UnrecognizedClaim(claim_id, kind, record, state)
    known = next((member for member in State if member.value == state), None)
    if known is None:
        return UnrecognizedClaim(claim_id, kind, record, state)
    return Found(claim=claim, state=known)


def stated_by_a_person(claim: Claim) -> bool:
    """
    A person states a claim as its producer, or through a report whose origin is `user`: the skill records the
    words of the user that way, with the orchestrating agent or the tracking script as producer.
    """
    match claim.evidence:
        case Report(origin="user"):
            return True
        case Report() | Passage() | Inference():
            pass
        case _:
            assert_never(claim.evidence)
    match claim.producer:
        case Person():
            return True
        case Script() | Agent():
            return False
        case _:
            assert_never(claim.producer)


def compute_claim_id(statement: AnyStatement, evidence: Evidence) -> ClaimId:
    """Defaults not hashed."""
    hashed = {
        "statement": statement.model_dump(mode="json", exclude_defaults=True),
        "evidence": evidence.model_dump(mode="json", exclude_defaults=True),
    }
    digest = hashlib.sha256(json.dumps(hashed, sort_keys=True).encode()).hexdigest()
    return ClaimId(f"c-{digest[:16]}")


def quote_occurs(quote: str, text: str) -> bool:
    """Whitespace-insensitive match."""
    return " ".join(quote.split()) in " ".join(text.split())


def quote_held(evidence: Evidence, text: str) -> bool:
    """A passage whose quote occurs in the text. A report and an inference quote nothing."""
    match evidence:
        case Passage(quote=quote):
            return quote_occurs(quote, text)
        case Report() | Inference():
            return False
        case _:
            assert_never(evidence)


def claims_quoted_in(text: str, claims: Iterable[Claim]) -> tuple[ClaimId, ...]:
    """Ids of claims quoted in the text."""
    return tuple(claim.id for claim in claims if quote_held(claim.evidence, text))


def basis_of(evidence: Evidence) -> tuple[ClaimId, ...]:
    """The claims that an inference rests on. A passage and a report rest on no claim."""
    match evidence:
        case Inference(rests_on=rests_on):
            return rests_on
        case Passage() | Report():
            return ()
        case _:
            assert_never(evidence)


def cited_revision(evidence: Evidence) -> str | None:
    match evidence:
        case Passage(revision=revision):
            return revision
        case Report() | Inference():
            return None
        case _:
            assert_never(evidence)


def holding_unit(claim: Claim, units: Iterable[SourceUnit]) -> SourceUnit | None:
    """First unit holding quote."""
    return next((unit for unit in units if claims_quoted_in(unit.text, [claim])), None)


class StoredCitation(BaseModel):
    """
    The parts of a stored claim record that the keep rule of a reading reads. A claim that this code does not
    recognize may still give them.
    """

    model_config = ConfigDict(frozen=True)

    statement: JsonValue
    evidence: Evidence
    recorded: AwareDatetime


@dataclass(frozen=True)
class Citing:
    """A claim of a document as the keep rule of a reading sees it: the text that compares its statement."""

    id: str
    statement: str
    evidence: Evidence
    recorded: datetime
    stale: bool


def citing_of(found: Found) -> Citing:
    claim = found.claim
    return Citing(claim.id, comparison_key(claim.statement), claim.evidence, claim.recorded, found.state is State.stale)


def reading_of(
    document: str,
    text: str,
    readers: tuple[ReaderVersion, ...],
    document_claims: Iterable[Found],
    unrecognized: Iterable[UnrecognizedClaim],
    producer: Script,
    recorded: AwareDatetime,
) -> Reading:
    """
    Keep the older claims whose quote is still in the text. A claim that this code does not recognize follows the
    same rule when its statement, evidence and time parse, compared by its kind and stored statement. Else it is
    kept when it is in force and left out when it is stale, so that it keeps its state.
    """
    revision = document_revision(text)
    citing = [citing_of(found) for found in document_claims if found.state is not State.rejected]
    as_stored: list[str] = []
    for claim in unrecognized:
        if claim.state == State.rejected:
            continue
        try:
            parts = StoredCitation.model_validate_json(claim.record)
        except ValidationError:
            if claim.state in State.in_force_values:
                as_stored.append(claim.id)
            continue
        statement = json.dumps(["unrecognized", claim.kind, parts.statement], sort_keys=True)
        citing.append(Citing(claim.id, statement, parts.evidence, parts.recorded, claim.state == State.stale))
    held = {each.statement for each in citing if cited_revision(each.evidence) == revision}
    candidates = sorted(
        (each for each in citing if cited_revision(each.evidence) != revision),
        key=lambda each: (each.stale, each.recorded, each.id),
    )
    kept: list[str] = []
    for each in candidates:
        if quote_held(each.evidence, text) and each.statement not in held:
            kept.append(each.id)
            held.add(each.statement)
    return Reading(
        document=document,
        revision=revision,
        producer=producer,
        recorded=recorded,
        kept=tuple(ClaimId(claim_id) for claim_id in (*kept, *as_stored)),
        readers=readers,
    )


def gone_count(readings: Iterable[Reading]) -> int:
    """Readings of gone documents."""
    gone = document_revision("")
    return sum(reading.revision == gone for reading in readings)


def with_path_containers(claims: Iterable[Claim], declared: AbstractSet[str]) -> tuple[Claim, ...]:
    """
    The claims, then a declaration of each container on the path of a thing that a claim declares, when neither the
    store nor a claim holds it. Each such declaration is made once, on the evidence of the first claim whose path
    holds the container, by its producer.
    """
    listed = tuple(claims)
    held = set(declared) | {key_of(ref) for claim in listed if (ref := declared_by(claim.statement)) is not None}
    added: list[Claim] = []
    for claim in listed:
        ref = declared_by(claim.statement)
        for container in () if ref is None else path_containers(ref):
            if key_of(container) in held:
                continue
            held.add(key_of(container))
            added.append(Claim.record(container_declaration(container), claim.evidence, claim.producer, claim.recorded))
    return (*listed, *added)
