"""The confidence of a statement: one fixed rule over who stated it, its verdicts and its state."""

from collections.abc import Sequence
from enum import StrEnum
from typing import assert_never

from agent_skills_mcp.atlas.claims import Agent, Claim, Method, Passage, Person, Rejected, Report, Script, State, Upheld


class Author(StrEnum):
    """Who stated a claim, for the confidence rule."""

    person = "person"
    script = "script"
    agent = "agent"


def author_of(claim: Claim) -> Author:
    """
    A person states a claim as its producer, or through a report whose origin is `user`: the skill records the
    words of the user that way, with the orchestrating agent or the tracking script as producer.
    """
    match claim.evidence:
        case Report(origin="user"):
            return Author.person
        case Report() | Passage():
            pass
        case _:
            assert_never(claim.evidence)
    match claim.producer:
        case Person():
            return Author.person
        case Script():
            return Author.script
        case Agent():
            return Author.agent
        case _:
            assert_never(claim.producer)


def confidence(author: Author, verdicts: Sequence[Upheld | Rejected], state: State) -> int | None:
    """
    The first row of the confidence table of model.md that applies. `verdicts` are in the order the atlas
    recorded them, so the last verdict of a person is the latest. None for a rejected claim.
    """
    person_verdicts = [verdict for verdict in verdicts if isinstance(verdict.producer, Person)]
    methods = {verdict.method for verdict in verdicts if isinstance(verdict, Upheld)}
    match state:
        case State.rejected:
            return None
        case State.stale:
            return 0
        case _ if author is Author.person or (person_verdicts and isinstance(person_verdicts[-1], Upheld)):
            return 100
        case State.contested:
            return 20
        case State.upheld if Method.reproduced in methods:
            return 90
        case State.upheld if Method.stated in methods:
            return 80
        case State.upheld if Method.implied in methods:
            return 60
        case State.upheld:
            raise ValueError("an upheld claim has a verdict that upholds it")
        case State.unverified:
            match author:
                case Author.script:
                    return 95
                case Author.agent:
                    return 40
                case _:
                    assert_never(author)
        case _:
            assert_never(state)
