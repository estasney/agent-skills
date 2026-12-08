import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum, nonmember
from typing import Annotated, Literal, Self, assert_never

from pydantic import AwareDatetime, Field, PositiveInt, ValidationError, model_validator

from agent_skills_mcp.atlas.base import AtlasRecord, ClaimId, ParsedClaimId, Text
from agent_skills_mcp.atlas.statements import AnyStatement, Statement, comparison_key
from agent_skills_mcp.atlas.units import ReaderVersion, SourceUnit, document_revision

type Evidence = Annotated[Passage | Report, Field(discriminator="kind")]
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
class UnrecognizedClaim:
    """
    A stored claim that this code does not recognize, such as one that a newer version wrote: its statement has a
    kind, a reference kind or a name of a closed list that this code does not know. It keeps the kind name of the
    claim row and the stored record as written.
    """

    id: str
    kind: str
    record: str


def stored_claim(claim_id: str, kind: str, record: str) -> Claim | UnrecognizedClaim:
    """A claim row of the store: the claim that its record holds, or an unrecognized claim when it does not parse."""
    try:
        return Claim.model_validate_json(record)
    except ValidationError:
        return UnrecognizedClaim(claim_id, kind, record)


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


def stated_by_a_person(claim: Claim) -> bool:
    """
    A person states a claim as its producer, or through a report whose origin is `user`: the skill records the
    words of the user that way, with the orchestrating agent or the tracking script as producer.
    """
    match claim.evidence:
        case Report(origin="user"):
            return True
        case Report() | Passage():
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


def claims_quoted_in(text: str, claims: Iterable[Claim]) -> tuple[ClaimId, ...]:
    """Ids of claims quoted in the text."""
    quoted: list[ClaimId] = []
    for claim in claims:
        match claim.evidence:
            case Passage(quote=quote):
                if quote_occurs(quote, text):
                    quoted.append(claim.id)
            case Report():
                pass
            case _:
                assert_never(claim.evidence)
    return tuple(quoted)


def cited_revision(claim: Claim) -> str | None:
    match claim.evidence:
        case Passage(revision=revision):
            return revision
        case Report():
            return None
        case _:
            assert_never(claim.evidence)


def holding_unit(claim: Claim, units: Iterable[SourceUnit]) -> SourceUnit | None:
    """First unit holding quote."""
    return next((unit for unit in units if claims_quoted_in(unit.text, [claim])), None)


def reading_of(
    document: str,
    text: str,
    readers: tuple[ReaderVersion, ...],
    document_claims: Iterable[Found],
    producer: Script,
    recorded: AwareDatetime,
) -> Reading:
    """Keep older claims whose quote still in text."""
    revision = document_revision(text)
    not_rejected = [found for found in document_claims if found.state is not State.rejected]
    held = {comparison_key(found.claim.statement) for found in not_rejected if cited_revision(found.claim) == revision}
    candidates = sorted(
        (found for found in not_rejected if cited_revision(found.claim) != revision),
        key=lambda found: (found.state is State.stale, found.claim.recorded, found.claim.id),
    )
    quoted = set(claims_quoted_in(text, (found.claim for found in candidates)))
    kept: list[ClaimId] = []
    for found in candidates:
        statement = comparison_key(found.claim.statement)
        if found.claim.id in quoted and statement not in held:
            kept.append(found.claim.id)
            held.add(statement)
    return Reading(
        document=document, revision=revision, producer=producer, recorded=recorded, kept=tuple(kept), readers=readers
    )


def gone_count(readings: Iterable[Reading]) -> int:
    """Readings of gone documents."""
    gone = document_revision("")
    return sum(reading.revision == gone for reading in readings)
