"""Claims and verdicts. A claim is never edited. Verdicts are separate records, and the index computes a claim's state."""

import hashlib
import json
from enum import StrEnum
from typing import Annotated, Literal, Self, assert_never

from pydantic import AwareDatetime, Field, model_validator

from agent_skills_mcp.atlas.evidence import Evidence
from agent_skills_mcp.atlas.names import AtlasModel, ClaimId, Name, TaskId, Text
from agent_skills_mcp.atlas.statements import Statement


class Tier(StrEnum):
    small = "small"
    mid = "mid"
    top = "top"


class ScriptProducer(AtlasModel):
    kind: Literal["script"] = "script"
    script: Name
    version: Name


class AgentProducer(AtlasModel):
    kind: Literal["agent"] = "agent"
    tier: Tier
    model: Name = Field(description="The model that ran the task, as the harness reported it")
    task: TaskId


class PersonProducer(AtlasModel):
    kind: Literal["person"] = "person"
    person: Text | None = None
    session: Name | None = None


type Producer = Annotated[ScriptProducer | AgentProducer | PersonProducer, Field(discriminator="kind")]


def compute_claim_id(statement: Statement, evidence: Evidence) -> ClaimId:
    """Hash of the statement and evidence without default values, so a new optional field keeps existing ids."""
    payload = json.dumps(
        [
            statement.model_dump(mode="json", exclude_defaults=True),
            evidence.model_dump(mode="json", exclude_defaults=True),
        ],
        sort_keys=True,
        separators=(",", ":"),
    )
    return "c-" + hashlib.sha256(payload.encode()).hexdigest()[:16]


class Claim(AtlasModel):
    """One statement with one piece of evidence. The same statement from two sources is two claims."""

    id: ClaimId
    statement: Statement
    evidence: Evidence
    producer: Producer
    recorded_at: AwareDatetime

    @model_validator(mode="after")
    def check_id(self) -> Self:
        expected = compute_claim_id(self.statement, self.evidence)
        if self.id != expected:
            raise ValueError(f"claim id {self.id} does not match its statement and evidence, which give {expected}")
        return self

    @classmethod
    def record(cls, statement: Statement, evidence: Evidence, producer: Producer, recorded_at: AwareDatetime) -> Self:
        return cls(
            id=compute_claim_id(statement, evidence),
            statement=statement,
            evidence=evidence,
            producer=producer,
            recorded_at=recorded_at,
        )


class VerificationMethod(StrEnum):
    blind_reextraction = "blind_reextraction"
    script_check = "script_check"
    person_confirmed = "person_confirmed"
    profile_check = "profile_check"


class Verified(AtlasModel):
    kind: Literal["verified"] = "verified"
    method: VerificationMethod


class Rejected(AtlasModel):
    kind: Literal["rejected"] = "rejected"
    reason: Text


class Disputed(AtlasModel):
    kind: Literal["disputed"] = "disputed"
    against: tuple[ClaimId, ...] = Field(min_length=1, description="Claims that contradict this one")


class Superseded(AtlasModel):
    """A newer claim replaces this one. The old claim stays, with the time it stopped being valid."""

    kind: Literal["superseded"] = "superseded"
    by: ClaimId


type Decision = Annotated[Verified | Rejected | Disputed | Superseded, Field(discriminator="kind")]


class Verdict(AtlasModel):
    claim: ClaimId
    decision: Decision
    producer: Producer
    decided_at: AwareDatetime

    @model_validator(mode="after")
    def check_other_claims(self) -> Self:
        match self.decision:
            case Disputed(against=against) if self.claim in against:
                raise ValueError("a claim cannot dispute itself")
            case Superseded(by=by) if by == self.claim:
                raise ValueError("a claim cannot supersede itself")
            case Verified() | Rejected() | Disputed() | Superseded():
                return self
            case _:
                assert_never(self.decision)
