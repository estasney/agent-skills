import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum, nonmember
from typing import Annotated, Literal, Self, assert_never

from pydantic import AwareDatetime, Field, PositiveInt, model_validator

from agent_skills_mcp.atlas.base import AtlasRecord, ClaimId, ParsedClaimId, Text
from agent_skills_mcp.atlas.statements import AnyStatement, Statement, comparison_key
from agent_skills_mcp.atlas.units import SourceUnit, document_revision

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
    not_stated: the unit does not say it. wrong_thing: the unit says it about another thing than the claim names.
    wrong_detail: the things are right, but a direction, transformation, mode or value differs.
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
    """
    The values of the states in force, for SQL. A claim in force holds its statement in the statement tables. A
    rejected or stale claim does not.
    """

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
    """One statement with its evidence. A claim is never edited: a verdict or a new claim follows it."""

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
    """
    The atlas saw a document at one revision. The script that plans or imports the document writes it. A claim
    that cites another revision than the one of the document's latest reading is stale, unless the reading keeps it.
    """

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


@dataclass(frozen=True)
class Found:
    """A claim as the index holds it, with its state."""

    claim: Claim
    state: State


def compute_claim_id(statement: AnyStatement, evidence: Evidence) -> ClaimId:
    """Fields left at their default are not hashed, so a new optional field keeps every existing id."""
    hashed = {
        "statement": statement.model_dump(mode="json", exclude_defaults=True),
        "evidence": evidence.model_dump(mode="json", exclude_defaults=True),
    }
    digest = hashlib.sha256(json.dumps(hashed, sort_keys=True).encode()).hexdigest()
    return ClaimId(f"c-{digest[:16]}")


def quote_occurs(quote: str, text: str) -> bool:
    """
    Each run of whitespace, line breaks included, counts as one space in the quote and in the text, so a quote
    still occurs after its lines were indented or wrapped again.
    """
    return " ".join(quote.split()) in " ".join(text.split())


def claims_quoted_in(text: str, claims: Iterable[Claim]) -> tuple[ClaimId, ...]:
    """
    The ids of the claims whose passage quote occurs in the text, as `quote_occurs` decides, the rule of the
    extraction boundary. A report quotes no text, so a claim with a report is never among them.
    """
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
    """
    The unit that a kept claim belongs to: the first of `units`, the units of the latest revision in the order of
    their lines, whose text holds the claim's quote. A claim belongs to one unit only, so it gets one review.
    """
    return next((unit for unit in units if claims_quoted_in(unit.text, [claim])), None)


def changed_documents(current: Mapping[str, str], seen: Mapping[str, str]) -> dict[str, str]:
    """
    `current` holds the text of each document that a plan or an import finds now. `seen` holds the revision of
    the latest reading of each document that the plan or import covers. Returns the text of each document whose
    revision is new. A covered document that is not found now is gone, and its text is empty.
    """
    texts = {**current, **{document: "" for document in seen if document not in current}}
    return {document: text for document, text in texts.items() if seen.get(document) != document_revision(text)}


def reading_of(
    document: str, text: str, document_claims: Iterable[Found], producer: Script, recorded: AwareDatetime
) -> Reading:
    """
    A reading of the document at the revision of `text`. It keeps each claim of the document that cites another
    revision, is not rejected, and whose quote occurs in the text. A stale claim is among them, so a claim comes
    back when its quote comes back. A kept claim keeps its id, its verdicts and its state. Empty text, for a
    document that is gone, keeps no claim.

    One statement stays in force once: a claim is not kept if a claim that cites the new revision and is not
    rejected states the same statement, and of kept claims with one statement only the first is kept, a claim in
    force before a stale one, then the earliest.
    """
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
    return Reading(document=document, revision=revision, producer=producer, recorded=recorded, kept=tuple(kept))


def gone_count(readings: Iterable[Reading]) -> int:
    """The readings of documents that are gone, which have the revision of the empty text."""
    gone = document_revision("")
    return sum(reading.revision == gone for reading in readings)
