"""
The boundary between a verifier and the atlas.

The verifier extracts the unit again before it sees any claim. A script compares that extraction with the
claims of the unit by statement. Only the claims that the verifier did not reproduce go back to it, and it
judges each of them. A person judges any claim through the same judgment types.
"""

from collections import Counter
from collections.abc import Iterable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Annotated, Literal, assert_never

from pydantic import AwareDatetime, Field
from pydantic.json_schema import SkipJsonSchema

from agent_skills_mcp.atlas.base import AtlasRecord, ParsedClaimId
from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Method,
    Passage,
    Person,
    Reason,
    Rejected,
    Report,
    Upheld,
    claims_quoted_in,
)
from agent_skills_mcp.atlas.index import Found, State
from agent_skills_mcp.atlas.render import cite, describe
from agent_skills_mcp.atlas.statements import comparison_key
from agent_skills_mcp.atlas.submission import Accepted, Refused


@dataclass(frozen=True)
class Comparison:
    upheld: tuple[Upheld, ...]
    """Verdicts on the unverified claims whose statement the verifier reproduced."""
    new_claims: tuple[Claim, ...]
    """The verifier's claims whose statement no claim of the unit states. A rejection can name one as replacement."""
    to_judge: tuple[Claim, ...]
    """The unverified claims whose statement the verifier did not reproduce."""


def held_statements(document_claims: Iterable[Found], text: str) -> set[str]:
    """
    The comparison keys of the statements that claims of one document hold: the claims that are unverified,
    upheld or contested, and the rejected claims whose quote occurs in `text`, the text that new claims cite. A
    rejection thus stands while the text that it judged stands. A stale claim holds no statement, and neither does
    a rejected claim whose text is gone, so a new revision can state it again.
    """
    held: set[str] = set()
    rejected: list[Claim] = []
    for found in document_claims:
        match found.state:
            case State.unverified | State.upheld | State.contested:
                held.add(comparison_key(found.claim.statement))
            case State.rejected:
                rejected.append(found.claim)
            case State.stale:
                pass
            case _:
                assert_never(found.state)
    quoted = set(claims_quoted_in(text, rejected))
    held.update(comparison_key(claim.statement) for claim in rejected if claim.id in quoted)
    return held


def not_held(claims: Iterable[Claim], document_claims: Sequence[Found], text: str) -> tuple[Claim, ...]:
    """
    The claims whose statement no claim of their document holds yet (`held_statements`, with `text` the text
    that the claims cite), and whose id the atlas does not hold. A claim that a new revision keeps holds its
    statement, so a second extraction adds no copy of it.
    """
    held = held_statements(document_claims, text)
    known_ids = {found.claim.id for found in document_claims}
    return tuple(claim for claim in claims if claim.id not in known_ids and comparison_key(claim.statement) not in held)


def compare_extractions(
    unit_claims: Iterable[Found],
    document_claims: Iterable[Found],
    unit_text: str,
    reproduced: Accepted,
    producer: Agent,
    recorded: AwareDatetime,
) -> Comparison:
    """
    `unit_claims` holds the claims of the unit, with their states. The verifier's own claims take no part, so a
    verifier never upholds a claim that it produced. Only unverified claims receive a verdict. A claim that is
    already upheld, rejected or contested keeps its verdicts, and its statement is not new. A stale claim cites
    text that is gone, so it takes no part.

    `document_claims` holds every claim of the unit's document. A statement that one of them holds in
    `unit_text` is not new either, also when the verifier itself claimed it in an earlier lease of the task.
    Statements that differ only in what `comparison_key` ignores are the same statement.
    """
    unverified: list[Claim] = []
    known = held_statements(document_claims, unit_text)
    for found in unit_claims:
        if found.claim.producer == producer:
            continue
        match found.state:
            case State.unverified:
                unverified.append(found.claim)
                known.add(comparison_key(found.claim.statement))
            case State.upheld | State.rejected | State.contested:
                known.add(comparison_key(found.claim.statement))
            case State.stale:
                pass
            case _:
                assert_never(found.state)
    reproduced_statements = {comparison_key(claim.statement) for claim in reproduced.claims}
    return Comparison(
        upheld=tuple(
            Upheld(outcome="upheld", claim=claim.id, producer=producer, recorded=recorded, method=Method.reproduced)
            for claim in unverified
            if comparison_key(claim.statement) in reproduced_statements
        ),
        new_claims=tuple(claim for claim in reproduced.claims if comparison_key(claim.statement) not in known),
        to_judge=tuple(claim for claim in unverified if comparison_key(claim.statement) not in reproduced_statements),
    )


def new_claim_line(claim: Claim) -> str:
    """One of the verifier's own new claims. The verifier wrote its lines and quote, so only the id is added."""
    return f"{claim.id}: {describe(claim.statement)}"


def judging_line(claim: Claim) -> str:
    """The verifier already holds the unit, so a passage is shown by its lines and quote only."""
    match claim.evidence:
        case Passage() as passage:
            return f"{new_claim_line(claim)} | L{passage.first_line}-L{passage.last_line} {passage.quote!r}"
        case Report():
            return f"{new_claim_line(claim)} | {cite(claim)}"
        case _:
            assert_never(claim.evidence)


class UpheldJudgment(AtlasRecord):
    """The source shows that the claim is correct."""

    outcome: Literal["upheld"]
    claim: ParsedClaimId
    method: Literal[Method.stated, Method.implied] = Field(
        description=(
            "stated: the cited lines state the claim. "
            "implied: the cited lines state it only together with other lines of the unit."
        )
    )


class RejectedJudgment(AtlasRecord):
    """The source does not show the claim."""

    outcome: Literal["rejected"]
    claim: ParsedClaimId
    reason: Reason
    replacement: ParsedClaimId | SkipJsonSchema[None] = Field(
        default=None,
        description="A claim that states the fact correctly, such as one of your new claims.",
    )


type Judgment = Annotated[UpheldJudgment | RejectedJudgment, Field(discriminator="outcome")]


@dataclass(frozen=True)
class Judged:
    verdicts: tuple[Upheld | Rejected, ...]


def replacement_problem(judgment: Judgment, candidates: AbstractSet[str], candidates_are: str) -> str | None:
    """`candidates_are` names the claims that may replace, for the problem line."""
    match judgment:
        case UpheldJudgment() | RejectedJudgment(replacement=None):
            return None
        case RejectedJudgment(replacement=replacement) if replacement == judgment.claim:
            return f"{judgment.claim} cannot replace itself"
        case RejectedJudgment(replacement=replacement) if replacement not in candidates:
            return f"replacement {replacement} is not {candidates_are}"
        case RejectedJudgment():
            return None
        case _:
            assert_never(judgment)


def repeated_judgments(judgments: Sequence[Judgment]) -> list[str]:
    counts = Counter(judgment.claim for judgment in judgments)
    return [f"{claim_id} has {count} judgments, it needs one" for claim_id, count in counts.items() if count > 1]


def verdict_of(judgment: Judgment, producer: Agent | Person, recorded: AwareDatetime) -> Upheld | Rejected:
    match judgment:
        case UpheldJudgment():
            return Upheld(
                outcome="upheld",
                claim=judgment.claim,
                producer=producer,
                recorded=recorded,
                method=judgment.method,
            )
        case RejectedJudgment():
            return Rejected(
                outcome="rejected",
                claim=judgment.claim,
                producer=producer,
                recorded=recorded,
                reason=judgment.reason,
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
    judged = {judgment.claim for judgment in judgments}
    problems = [
        *(
            f"judgments.{position}: {judgment.claim} is not a listed claim"
            for position, judgment in enumerate(judgments)
            if judgment.claim not in listed
        ),
        *(
            f"judgments.{position}: {problem}"
            for position, judgment in enumerate(judgments)
            if (problem := replacement_problem(judgment, unit_claims, "a claim of this unit")) is not None
        ),
        *repeated_judgments(judgments),
        *(f"{claim_id} has no judgment" for claim_id in listed if claim_id not in judged),
    ]
    if problems:
        return Refused(tuple(problems))
    return Judged(tuple(verdict_of(judgment, producer, recorded) for judgment in judgments))


def record_verdicts(
    judgments: Sequence[Judgment], existing: AbstractSet[str], producer: Person, recorded: AwareDatetime
) -> Judged | Refused:
    """
    A person's decisions on any claims, such as contested ones. `existing` holds the id of each claim in the atlas.
    """
    problems = [
        *(
            f"judgments.{position}: {judgment.claim} is not a claim of the atlas"
            for position, judgment in enumerate(judgments)
            if judgment.claim not in existing
        ),
        *(
            f"judgments.{position}: {problem}"
            for position, judgment in enumerate(judgments)
            if (problem := replacement_problem(judgment, existing, "a claim of the atlas")) is not None
        ),
        *repeated_judgments(judgments),
    ]
    if problems:
        return Refused(tuple(problems))
    return Judged(tuple(verdict_of(judgment, producer, recorded) for judgment in judgments))
