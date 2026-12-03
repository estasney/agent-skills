"""
The boundary between a verifier and the atlas.

The verifier extracts the unit again before it sees any claim. A script compares that extraction with the
claims of the unit by statement. Only the claims that the verifier did not reproduce go back to it, and it
judges each of them.
"""

from collections import Counter
from collections.abc import Iterable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Literal, assert_never

from pydantic import AwareDatetime, Field

from agent_skills_mcp.atlas.base import AtlasRecord, ParsedClaimId
from agent_skills_mcp.atlas.claims import Agent, Claim, Passage, Rejected, Report, Upheld
from agent_skills_mcp.atlas.index import Found, State
from agent_skills_mcp.atlas.render import cite, describe
from agent_skills_mcp.atlas.statements import AnyStatement
from agent_skills_mcp.atlas.submission import Accepted, Refused


@dataclass(frozen=True)
class Comparison:
    upheld: tuple[Upheld, ...]
    """Verdicts on the unverified claims whose statement the verifier reproduced."""
    new_claims: tuple[Claim, ...]
    """The verifier's claims whose statement no claim of the unit states."""
    to_judge: tuple[Claim, ...]
    """The unverified claims whose statement the verifier did not reproduce."""


def compare_extractions(
    existing: Iterable[Found], reproduced: Accepted, producer: Agent, recorded: AwareDatetime
) -> Comparison:
    """
    `existing` holds the claims that cite the unit, with their states. Only unverified claims receive a verdict.
    A claim that is already upheld, rejected or contested keeps its verdicts, and its statement is not new.
    A stale claim cites an older revision, so the verifier's claim of the same statement is new.
    """
    unverified: list[Claim] = []
    known: set[AnyStatement] = set()
    for found in existing:
        match found.state:
            case State.unverified:
                unverified.append(found.claim)
                known.add(found.claim.statement)
            case State.upheld | State.rejected | State.contested:
                known.add(found.claim.statement)
            case State.stale:
                pass
            case _:
                assert_never(found.state)
    reproduced_statements = [claim.statement for claim in reproduced.claims]
    return Comparison(
        upheld=tuple(
            Upheld(outcome="upheld", claim=claim.id, producer=producer, recorded=recorded, method="reproduced")
            for claim in unverified
            if claim.statement in reproduced_statements
        ),
        new_claims=tuple(claim for claim in reproduced.claims if claim.statement not in known),
        to_judge=tuple(claim for claim in unverified if claim.statement not in reproduced_statements),
    )


def judging_line(claim: Claim) -> str:
    """The verifier already holds the unit, so a passage is shown by its lines and quote only."""
    match claim.evidence:
        case Passage() as passage:
            return (
                f"{claim.id}: {describe(claim.statement)} | "
                f"L{passage.first_line}-L{passage.last_line} {passage.quote!r}"
            )
        case Report():
            return f"{claim.id}: {describe(claim.statement)} | {cite(claim)}"
        case _:
            assert_never(claim.evidence)


class Method(StrEnum):
    stated = "stated"
    """The cited lines state the claim."""
    implied = "implied"
    """The cited lines state the claim only together with other lines of the unit."""


class Reason(StrEnum):
    not_stated = "not_stated"
    """The unit does not say it."""
    wrong_thing = "wrong_thing"
    """The unit says it about another thing than the claim names."""
    wrong_detail = "wrong_detail"
    """The unit names the same things, but a detail differs: a direction, a transformation, a mode or a value."""


class UpheldJudgment(AtlasRecord):
    """The unit shows that the claim is correct."""

    outcome: Literal["upheld"]
    claim: ParsedClaimId = Field(description="The id of a listed claim, such as c-0123456789abcdef.")
    method: Method = Field(
        description=(
            "stated: the cited lines state the claim. "
            "implied: the cited lines state it only together with other lines of the unit."
        )
    )


class RejectedJudgment(AtlasRecord):
    """The unit does not show the claim."""

    outcome: Literal["rejected"]
    claim: ParsedClaimId = Field(description="The id of a listed claim, such as c-0123456789abcdef.")
    reason: Reason = Field(
        description=(
            "not_stated: the unit does not say it. "
            "wrong_thing: the unit says it about another thing than the claim names. "
            "wrong_detail: the things are right, but a direction, transformation, mode or value differs."
        )
    )
    replacement: ParsedClaimId | None = Field(
        default=None,
        description=(
            "The id of a claim of this unit that states the fact correctly, often one from your own extraction. "
            "Leave it out if there is none."
        ),
    )


type Judgment = Annotated[
    UpheldJudgment | RejectedJudgment,
    Field(
        description="Your judgment of one listed claim, after you read its lines in the unit.",
        discriminator="outcome",
    ),
]


@dataclass(frozen=True)
class Judged:
    verdicts: tuple[Upheld | Rejected, ...]


def replacement_problem(judgment: Judgment, unit_claims: AbstractSet[str]) -> str | None:
    match judgment:
        case UpheldJudgment() | RejectedJudgment(replacement=None):
            return None
        case RejectedJudgment(replacement=replacement) if replacement == judgment.claim:
            return f"{judgment.claim} cannot replace itself"
        case RejectedJudgment(replacement=replacement) if replacement not in unit_claims:
            return f"replacement {replacement} is not a claim of this unit"
        case RejectedJudgment():
            return None
        case _:
            assert_never(judgment)


def verdict_of(judgment: Judgment, producer: Agent, recorded: AwareDatetime) -> Upheld | Rejected:
    match judgment:
        case UpheldJudgment():
            return Upheld(
                outcome="upheld",
                claim=judgment.claim,
                producer=producer,
                recorded=recorded,
                method=judgment.method.value,
            )
        case RejectedJudgment():
            return Rejected(
                outcome="rejected",
                claim=judgment.claim,
                producer=producer,
                recorded=recorded,
                reason=judgment.reason.value,
                replacement=judgment.replacement,
            )
        case _:
            assert_never(judgment)


def accept_judgments(
    judgments: Sequence[Judgment],
    to_judge: Sequence[Claim],
    unit_claims: AbstractSet[str],
    producer: Agent,
    recorded: AwareDatetime,
) -> Judged | Refused:
    """`unit_claims` holds the id of each claim that cites the unit, the verifier's new claims included."""
    listed = [claim.id for claim in to_judge]
    counts = Counter(judgment.claim for judgment in judgments)
    problems = [
        *(
            f"judgments.{position}: {judgment.claim} is not a listed claim"
            for position, judgment in enumerate(judgments)
            if judgment.claim not in listed
        ),
        *(
            f"judgments.{position}: {problem}"
            for position, judgment in enumerate(judgments)
            if (problem := replacement_problem(judgment, unit_claims)) is not None
        ),
        *(f"{claim_id} has {counts[claim_id]} judgments, it needs one" for claim_id in listed if counts[claim_id] > 1),
        *(f"{claim_id} has no judgment" for claim_id in listed if counts[claim_id] == 0),
    ]
    if problems:
        return Refused(tuple(problems))
    return Judged(tuple(verdict_of(judgment, producer, recorded) for judgment in judgments))
