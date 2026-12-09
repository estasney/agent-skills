"""
The support of a claim: the answer to "why does the atlas say this". It lists the evidence of the claim, each
verdict on it and its state. It holds no score and no level.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import assert_never

from agent_skills_mcp.atlas.base import known_or_other
from agent_skills_mcp.atlas.claims import (
    Claim,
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
class Support:
    """
    A claim with its evidence, each verdict on it in the order the atlas recorded them, and its state. A verdict
    that this code does not recognize is kept apart, as stored, and takes no part in the choice of a value.
    """

    claim: Claim
    evidence: CitedPassage | CitedReport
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


def support_of(
    claim: Claim,
    state: State,
    verdicts: Sequence[StoredVerdict],
    kinds: Mapping[DocumentRevision, str],
    turns: Sequence[StoredTurn],
    standing: Mapping[str, Standing],
) -> Support:
    """
    The support of one claim from stored values: `verdicts` in the order the atlas recorded them, `kinds` by
    document revision, the turns of the cited transcript revision, and the standing of each person by person key.
    """
    match claim.evidence:
        case Passage() as passage:
            evidence: CitedPassage | CitedReport = CitedPassage(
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
        case Report() as report:
            evidence = CitedReport(origin=report.origin, content=report.content)
        case _:
            assert_never(claim.evidence)
    return Support(
        claim=claim,
        evidence=evidence,
        verdicts=tuple(verdict for verdict in verdicts if not isinstance(verdict, UnrecognizedVerdict)),
        unrecognized_verdicts=tuple(verdict for verdict in verdicts if isinstance(verdict, UnrecognizedVerdict)),
        state=state,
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
