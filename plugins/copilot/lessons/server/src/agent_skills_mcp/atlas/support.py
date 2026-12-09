"""
The support of a claim: the answer to "why does the atlas say this". It lists the evidence of the claim, each
verdict on it and its state. The support of an inferred claim lists the support of each claim that it rests on. It
holds no score and no level.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import assert_never

from agent_skills_mcp.atlas.base import ClaimId, known_or_other
from agent_skills_mcp.atlas.claims import (
    Claim,
    Inference,
    InferenceMethodName,
    Passage,
    Person,
    Rejected,
    Report,
    State,
    StoredVerdict,
    UnrecognizedVerdict,
    Upheld,
)
from agent_skills_mcp.atlas.sources import (
    DocumentRevision,
    SourceKind,
    SourceKindName,
    Standing,
    StoredTurn,
    speakers_in,
)
from agent_skills_mcp.atlas.statements import AuthorityLevel


@dataclass(frozen=True)
class Speaker:
    """
    A person who speaks in the lines of a transcript passage. The name and the role are those of its standing, if
    it has one. A person without an authority claim in force has the authority unknown.
    """

    person: str
    name: str | None
    role: str | None
    authority: AuthorityLevel


@dataclass(frozen=True)
class CitedPassage:
    """
    A passage with the kind of its source revision, the persons who speak in its lines, and whether a line of it
    has no speaker, such as a line before the first turn of a transcript. Only a transcript has speakers.
    """

    source: str
    kind: SourceKindName
    revision: str
    first_line: int
    last_line: int
    quote: str
    speakers: tuple[Speaker, ...]
    lines_without_speaker: bool


@dataclass(frozen=True)
class CitedReport:
    """A report: who reported it and their words."""

    origin: str
    content: str


@dataclass(frozen=True)
class UnreadBasis:
    """
    A claim that an inferred claim rests on and that this code does not read: the store holds it in a form that this
    code does not recognize, or does not hold it.
    """

    claim: ClaimId


@dataclass(frozen=True)
class CitedInference:
    """An inference: its method, its reason, and the support of each claim that it rests on, in claim id order."""

    method: InferenceMethodName
    reason: str
    rests_on: tuple["Support | UnreadBasis", ...]


@dataclass(frozen=True)
class Support:
    """
    A claim with its evidence, each verdict on it in the order the atlas recorded them, and its state. A verdict
    that this code does not recognize is kept apart, as stored, and takes no part in the choice of a value.
    """

    claim: Claim
    evidence: CitedPassage | CitedReport | CitedInference
    verdicts: tuple[Upheld | Rejected, ...]
    unrecognized_verdicts: tuple[UnrecognizedVerdict, ...]
    state: State

    @property
    def decided_by(self) -> str | None:
        """The name of the person whose latest verdict gives the state, if a person's verdict does."""
        by_persons = [verdict for verdict in self.verdicts if isinstance(verdict.producer, Person)]
        if not by_persons or by_persons[-1].outcome != self.state:
            return None
        return by_persons[-1].producer.name


@dataclass(frozen=True)
class HeldClaim:
    """A claim as the store holds it, with its state and its verdicts in the order the atlas recorded them."""

    claim: Claim
    state: State
    verdicts: tuple[StoredVerdict, ...]


def supports_of(
    held: Mapping[ClaimId, HeldClaim],
    kinds: Mapping[DocumentRevision, str],
    turns: Sequence[StoredTurn],
    standing: Mapping[str, Standing],
) -> dict[ClaimId, Support]:
    """
    The support of each held claim from stored values: `kinds` by document revision, the turns of the cited
    transcript revisions, and the standing of each person by person key. An inferred claim cites the support of each
    claim that it rests on; one that `held` lacks is an unread basis. Ids are hashes of the evidence, which names the
    claims it rests on, so no claim rests on itself through others.
    """
    built: dict[ClaimId, Support] = {}

    def basis(claim_id: ClaimId) -> Support | UnreadBasis:
        return support(claim_id) if claim_id in held else UnreadBasis(claim_id)

    def support(claim_id: ClaimId) -> Support:
        if claim_id in built:
            return built[claim_id]
        item = held[claim_id]
        claim = item.claim
        match claim.evidence:
            case Passage() as passage:
                evidence: CitedPassage | CitedReport | CitedInference = cited_passage(passage, kinds, turns, standing)
            case Report() as report:
                evidence = CitedReport(origin=report.origin, content=report.content)
            case Inference() as inference:
                evidence = CitedInference(
                    method=inference.method,
                    reason=inference.reason,
                    rests_on=tuple(basis(rested) for rested in inference.rests_on),
                )
            case _:
                assert_never(claim.evidence)
        built[claim_id] = Support(
            claim=claim,
            evidence=evidence,
            verdicts=tuple(verdict for verdict in item.verdicts if not isinstance(verdict, UnrecognizedVerdict)),
            unrecognized_verdicts=tuple(
                verdict for verdict in item.verdicts if isinstance(verdict, UnrecognizedVerdict)
            ),
            state=item.state,
        )
        return built[claim_id]

    return {claim_id: support(claim_id) for claim_id in held}


def cited_passage(
    passage: Passage,
    kinds: Mapping[DocumentRevision, str],
    turns: Sequence[StoredTurn],
    standing: Mapping[str, Standing],
) -> CitedPassage:
    """A passage with the kind of its revision, its speakers, and whether a line of it has no speaker."""
    return CitedPassage(
        source=passage.document,
        kind=known_or_other(SourceKind, kinds[DocumentRevision(passage.document, passage.revision)]),
        revision=passage.revision,
        first_line=passage.first_line,
        last_line=passage.last_line,
        quote=passage.quote,
        speakers=tuple(speaker(person, standing.get(person)) for person in speakers_in(passage, turns)),
        lines_without_speaker=any(
            not any(
                turn.document == passage.document
                and turn.revision == passage.revision
                and turn.first_line <= line <= turn.last_line
                for turn in turns
            )
            for line in range(passage.first_line, passage.last_line + 1)
        ),
    )


def speaker(person: str, standing: Standing | None) -> Speaker:
    if standing is None:
        return Speaker(person=person, name=None, role=None, authority=AuthorityLevel.unknown)
    return Speaker(
        person=person,
        name=None if standing.name is None else standing.name.value,
        role=None if standing.role is None else standing.role.value,
        authority=AuthorityLevel.unknown if standing.authority is None else standing.authority.value,
    )
