import hashlib
import json
from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, ConfigDict, Field, PositiveInt, model_validator

from agent_skills_mcp.atlas.names import ClaimId, ParsedClaimId, ParsedTermName, ParsedThingKey, Text
from agent_skills_mcp.models.base import Model


class AtlasRecord(Model):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ThingValue(AtlasRecord):
    thing: ParsedThingKey


class TextValue(AtlasRecord):
    text: Text


type Value = ThingValue | TextValue


class Qualifier(AtlasRecord):
    """A named value that narrows a statement. The name is a predicate of the vocabulary."""

    name: ParsedTermName
    value: Value


class Statement(AtlasRecord):
    """One fact: the subject, a predicate of the vocabulary, and a thing or a text value."""

    subject: ParsedThingKey
    predicate: ParsedTermName
    value: Value
    qualifiers: tuple[Qualifier, ...] = ()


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


type Evidence = Annotated[Passage | Report, Field(discriminator="kind")]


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


type Producer = Annotated[Script | Agent | Person, Field(discriminator="kind")]


def compute_claim_id(statement: Statement, evidence: Evidence) -> ClaimId:
    """Fields left at their default are not hashed, so a new optional field keeps every existing id."""
    hashed = {
        "statement": statement.model_dump(mode="json", exclude_defaults=True),
        "evidence": evidence.model_dump(mode="json", exclude_defaults=True),
    }
    digest = hashlib.sha256(json.dumps(hashed, sort_keys=True).encode()).hexdigest()
    return ClaimId(f"c-{digest[:16]}")


class Claim(AtlasRecord):
    """One statement with its evidence. A claim is never edited: a verdict or a new claim follows it."""

    id: ParsedClaimId
    statement: Statement
    evidence: Evidence
    producer: Producer
    recorded: AwareDatetime

    @classmethod
    def record(cls, statement: Statement, evidence: Evidence, producer: Producer, recorded: AwareDatetime) -> Self:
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
    method: Text = Field(description="How the producer checked the claim.")


class Rejected(AtlasRecord):
    outcome: Literal["rejected"]
    claim: ParsedClaimId
    producer: Producer
    recorded: AwareDatetime
    reason: Text
    replacement: ParsedClaimId | None = Field(default=None, description="The claim that states the fact correctly.")

    @model_validator(mode="after")
    def check_replacement(self) -> Self:
        if self.replacement == self.claim:
            raise ValueError("a claim cannot replace itself")
        return self


type Verdict = Annotated[Upheld | Rejected, Field(discriminator="outcome")]


class Trait(StrEnum):
    """What a general query may assume about a predicate. A query reads traits and never a predicate's name."""

    classifies = "classifies"
    """The text value names a kind of the subject."""
    names = "names"
    """The text value is a name that people or systems use for the subject."""
    derivation = "derivation"
    """The subject's data comes from the object."""
    applies_to_contents = "applies_to_contents"
    """The statement also holds for each thing that the subject contains."""
    applies_to_derived = "applies_to_derived"
    """The statement also holds for each thing whose data comes from the subject."""


class Kind(AtlasRecord):
    term: Literal["kind"]
    name: ParsedTermName
    definition: Text = Field(description="Tells an agent when a thing is of this kind.")
    broader: ParsedTermName | None = Field(default=None, description="A kind that includes this one.")


class Predicate(AtlasRecord):
    term: Literal["predicate"]
    name: ParsedTermName
    definition: Text = Field(description="Tells an agent when to state this and what the value holds.")
    traits: tuple[Trait, ...] = ()


type Term = Annotated[Kind | Predicate, Field(discriminator="term")]
