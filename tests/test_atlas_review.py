from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter

from agent_skills_mcp.atlas.claims import Agent, Claim, Passage, Rejected, Upheld
from agent_skills_mcp.atlas.index import Found, State
from agent_skills_mcp.atlas.review import (
    Comparison,
    Judged,
    Judgment,
    accept_judgments,
    compare_extractions,
    judging_line,
)
from agent_skills_mcp.atlas.submission import Accepted, Refused
from tests.atlas_payloads import Payload, field, parse


def recorded() -> datetime:
    return datetime(2026, 12, 2, tzinfo=UTC)


def verifier() -> Agent:
    return Agent(kind="agent", name="verifier", model="top")


def passage_claim(statement: Payload, line: int, quote: str, producer: Agent) -> Claim:
    return Claim.record(
        parse(statement),
        Passage(
            kind="passage",
            document="dw/jobs/load_customers.sql",
            revision="3f2c1d9",
            first_line=line,
            last_line=line,
            quote=quote,
        ),
        producer,
        datetime(2026, 12, 1, tzinfo=UTC),
    )


def extractor() -> Agent:
    return Agent(kind="agent", name="extractor", model="small")


def derivation(source: str, expression: str | None = None) -> Payload:
    return {
        "kind": "derivation",
        "target": field("dw", "sales", "customers", "region"),
        "source": field("crm", "public", "customer", source),
        "transformation": "transformation",
        **({} if expression is None else {"expression": expression}),
    }


def region_claim() -> Claim:
    return passage_claim(derivation("postal_code"), 3, "substr(postal_code, 1, 2)", extractor())


def key_claim() -> Claim:
    return passage_claim(derivation("customer_id"), 2, "select customer_id", extractor())


def compare(existing: list[Found], reproduced: list[Claim]) -> Comparison:
    return compare_extractions(existing, Accepted(tuple(reproduced)), verifier(), recorded())


def test_reproduced_statement_is_upheld_even_with_another_quote() -> None:
    """
    Arrange: an unverified claim, and a verifier claim of the same statement that quotes other lines.
    Act: compare the two extractions.
    Assert: the claim is upheld, the verifier's claim is not new, and nothing is left to judge.
    """
    reproduced = passage_claim(derivation("postal_code"), 2, "select customer_id", verifier())

    comparison = compare([Found(region_claim(), State.unverified)], [reproduced])

    assert comparison == Comparison(
        upheld=(
            Upheld(
                outcome="upheld",
                claim=region_claim().id,
                producer=verifier(),
                recorded=recorded(),
                method="reproduced",
            ),
        ),
        new_claims=(),
        to_judge=(),
    )


def test_statement_only_the_verifier_found_is_new_and_a_missed_claim_goes_to_judgment() -> None:
    """
    Arrange: an unverified claim, and a verifier claim of another statement.
    Act: compare the two extractions.
    Assert: the verifier's claim is new, and the claim it did not reproduce is listed for judgment.
    """
    found_by_verifier = passage_claim(derivation("postal_code", "substr(postal_code, 1, 2)"), 3, "substr", verifier())

    comparison = compare([Found(key_claim(), State.unverified)], [found_by_verifier])

    assert comparison == Comparison(upheld=(), new_claims=(found_by_verifier,), to_judge=(key_claim(),))


def test_already_rejected_claim_takes_no_part() -> None:
    """
    Arrange: a rejected claim, and a verifier claim of the same statement.
    Act: compare the two extractions.
    Assert: the rejected claim gets no verdict and no judgment, and its statement does not return as a new claim.
    """
    reproduced = passage_claim(derivation("postal_code"), 3, "postal_code", verifier())

    comparison = compare([Found(region_claim(), State.rejected)], [reproduced])

    assert comparison == Comparison(upheld=(), new_claims=(), to_judge=())


def test_line_to_judge_shows_id_statement_lines_and_quote() -> None:
    """
    Arrange: a claim on line 3.
    Act: render its line for the verifier.
    Assert: the line holds the id, the statement, the lines and the quote.
    """
    claim = region_claim()

    line = judging_line(claim)

    assert line == (
        f"{claim.id}: field:dw/sales/customers/region <- field:crm/public/customer/postal_code (transformation)"
        " | L3-L3 'substr(postal_code, 1, 2)'"
    )


def judgments(payloads: list[Payload]) -> tuple[Judgment, ...]:
    return TypeAdapter(tuple[Judgment, ...]).validate_python(payloads)


def judge(payloads: list[Payload]) -> Judged | Refused:
    return accept_judgments(
        judgments(payloads),
        (region_claim(), key_claim()),
        {region_claim().id, key_claim().id},
        verifier(),
        recorded(),
    )


def test_one_judgment_per_listed_claim_becomes_verdicts() -> None:
    """
    Arrange: two listed claims, one upheld and one rejected with the other as its replacement.
    Act: accept the judgments.
    Assert: each becomes a verdict by the verifier.
    """
    result = judge(
        [
            {"outcome": "upheld", "claim": region_claim().id, "method": "stated"},
            {"outcome": "rejected", "claim": key_claim().id, "reason": "wrong_thing", "replacement": region_claim().id},
        ]
    )

    assert result == Judged(
        (
            Upheld(
                outcome="upheld", claim=region_claim().id, producer=verifier(), recorded=recorded(), method="stated"
            ),
            Rejected(
                outcome="rejected",
                claim=key_claim().id,
                producer=verifier(),
                recorded=recorded(),
                reason="wrong_thing",
                replacement=region_claim().id,
            ),
        )
    )


@pytest.mark.parametrize(
    ("payloads", "problem"),
    [
        pytest.param(
            [{"outcome": "upheld", "claim": region_claim().id, "method": "stated"}],
            f"{key_claim().id} has no judgment",
            id="a missing judgment",
        ),
        pytest.param(
            [
                {"outcome": "upheld", "claim": region_claim().id, "method": "stated"},
                {"outcome": "upheld", "claim": key_claim().id, "method": "stated"},
                {"outcome": "rejected", "claim": "c-0000000000000000", "reason": "not_stated"},
            ],
            "judgments.2: c-0000000000000000 is not a listed claim",
            id="an unknown claim id",
        ),
        pytest.param(
            [
                {"outcome": "upheld", "claim": region_claim().id, "method": "stated"},
                {
                    "outcome": "rejected",
                    "claim": key_claim().id,
                    "reason": "wrong_detail",
                    "replacement": "c-0000000000000000",
                },
            ],
            "judgments.1: replacement c-0000000000000000 is not a claim of this unit",
            id="a replacement that is not a claim of the unit",
        ),
    ],
)
def test_judgments_with_one_problem_are_refused_whole(payloads: list[Payload], problem: str) -> None:
    """
    Arrange: judgments that break the boundary in one way.
    Act: accept the judgments.
    Assert: they are refused and the only problem says what to correct.
    """
    assert judge(payloads) == Refused((problem,))
