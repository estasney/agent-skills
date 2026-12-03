"""A claim's state, computed from its verdicts. The latest verdict decides."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import assert_never

from agent_skills_mcp.atlas.claims import Claim, Disputed, Rejected, Superseded, Verdict, Verified
from agent_skills_mcp.atlas.names import ClaimId


class ClaimState(StrEnum):
    unverified = "unverified"
    verified = "verified"
    rejected = "rejected"
    disputed = "disputed"
    superseded = "superseded"


@dataclass(frozen=True)
class UnverifiedClaim:
    claim: Claim

    @property
    def state(self) -> ClaimState:
        return ClaimState.unverified


@dataclass(frozen=True)
class DecidedClaim:
    claim: Claim
    verdict: Verdict

    @property
    def state(self) -> ClaimState:
        match self.verdict.decision:
            case Verified():
                return ClaimState.verified
            case Rejected():
                return ClaimState.rejected
            case Disputed():
                return ClaimState.disputed
            case Superseded():
                return ClaimState.superseded
            case _:
                assert_never(self.verdict.decision)


type ClaimStatus = UnverifiedClaim | DecidedClaim


class Visibility(StrEnum):
    """Which claims a query reads. Lookup reads verified claims unless the caller asks for more."""

    verified = "verified"
    unverified_too = "unverified_too"

    def admits(self, state: ClaimState) -> bool:
        match self:
            case Visibility.verified:
                return state is ClaimState.verified
            case Visibility.unverified_too:
                return state in {ClaimState.verified, ClaimState.unverified, ClaimState.disputed}
            case _:
                assert_never(self)


def compute_statuses(claims: Iterable[Claim], verdicts: Sequence[Verdict]) -> dict[ClaimId, ClaimStatus]:
    """One status per claim id. A claim recorded twice counts once. A verdict on an unknown claim is an error."""
    by_id = {claim.id: claim for claim in reversed(list(claims))}
    unknown = sorted({verdict.claim for verdict in verdicts} - by_id.keys())
    if unknown:
        raise ValueError(f"verdicts name claims that do not exist: {', '.join(unknown)}")
    latest: dict[ClaimId, Verdict] = {}
    for verdict in sorted(verdicts, key=lambda verdict: verdict.decided_at):
        latest[verdict.claim] = verdict
    return {
        claim_id: DecidedClaim(claim, latest[claim_id]) if claim_id in latest else UnverifiedClaim(claim)
        for claim_id, claim in by_id.items()
    }


def visible_claims(statuses: Iterable[ClaimStatus], visibility: Visibility) -> list[Claim]:
    return [status.claim for status in statuses if visibility.admits(status.state)]
