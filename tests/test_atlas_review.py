from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter, ValidationError

from agent_skills_mcp.atlas.claims import Agent, Claim, Method, Passage, Person, Reason, Rejected, Upheld
from agent_skills_mcp.atlas.index import Found, State
from agent_skills_mcp.atlas.review import (
    Comparison,
    Judged,
    Judgment,
    accept_judgments,
    compare_extractions,
    judging_line,
    new_claim_line,
    record_verdicts,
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
    """The claims of the unit are all the claims of its document, and the unit's text holds no quote."""
    return compare_extractions(existing, existing, "", Accepted(tuple(reproduced)), verifier(), recorded())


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
                method=Method.reproduced,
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


def test_statement_reproduced_with_other_line_breaks_is_upheld() -> None:
    """
    Arrange: an unverified claim whose expression is on one line, and a verifier claim of the same derivation whose
    expression spans two lines.
    Act: compare the two extractions.
    Assert: the claim is upheld and the verifier's claim is not new.
    """
    claim = passage_claim(derivation("postal_code", "substr(postal_code, 1, 2)"), 3, "substr", extractor())
    reproduced = passage_claim(derivation("postal_code", "substr(postal_code,\n  1, 2)"), 3, "substr", verifier())

    comparison = compare([Found(claim, State.unverified)], [reproduced])

    assert ([verdict.claim for verdict in comparison.upheld], comparison.new_claims) == ([claim.id], ())


def test_already_rejected_claim_takes_no_part() -> None:
    """
    Arrange: a rejected claim, and a verifier claim of the same statement.
    Act: compare the two extractions.
    Assert: the rejected claim gets no verdict and no judgment, and its statement does not return as a new claim.
    """
    reproduced = passage_claim(derivation("postal_code"), 3, "postal_code", verifier())

    comparison = compare([Found(region_claim(), State.rejected)], [reproduced])

    assert comparison == Comparison(upheld=(), new_claims=(), to_judge=())


def test_verifier_does_not_uphold_its_own_claim() -> None:
    """
    Arrange: an unverified claim that the verifier added in an earlier lease of the review, and an extractor's
    unverified claim.
    Act: the verifier submits the same claim again, and nothing else.
    Assert: the verifier's own claim gets no verdict, no judgment and no copy; only the extractor's claim is
    judged.
    """
    own = passage_claim(derivation("postal_code"), 3, "substr(postal_code, 1, 2)", verifier())

    comparison = compare([Found(own, State.unverified), Found(key_claim(), State.unverified)], [own])

    assert comparison == Comparison(upheld=(), new_claims=(), to_judge=(key_claim(),))


@pytest.mark.parametrize(
    ("unit_text", "new_sources"),
    [
        pytest.param("customer_id\npostal_code", ["customer_id"], id="the rejected quote is not in the unit"),
        pytest.param("select customer_id\nfrom customer", [], id="the rejected quote is in the unit"),
    ],
)
def test_statement_that_another_unit_of_the_document_holds_is_not_new(unit_text: str, new_sources: list[str]) -> None:
    """
    Arrange: a unit without claims, in a document whose other unit holds an unverified claim and a rejected claim.
    Act: the verifier states both statements in this unit.
    Assert: the held statement is not new; the rejected statement is new only if the unit's text lacks the quote
    of the rejected claim, because a rejection stands while the text it judged stands.
    """
    rejected = passage_claim(derivation("customer_id"), 2, "select customer_id", extractor())
    reproduced = [
        passage_claim(derivation("postal_code"), 9, "postal_code", verifier()),
        passage_claim(derivation("customer_id"), 8, "customer_id", verifier()),
    ]

    comparison = compare_extractions(
        [],
        [Found(region_claim(), State.unverified), Found(rejected, State.rejected)],
        unit_text,
        Accepted(tuple(reproduced)),
        verifier(),
        recorded(),
    )

    assert (comparison.upheld, comparison.to_judge) == ((), ())
    assert [claim.statement for claim in comparison.new_claims] == [parse(derivation(source)) for source in new_sources]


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


def test_line_of_a_new_claim_shows_id_and_statement() -> None:
    """
    Arrange: a claim that the verifier found on line 3.
    Act: render its line for the verifier, which wrote the lines and the quote itself.
    Assert: the line holds the id and the statement, so a rejection can name it as replacement.
    """
    claim = passage_claim(derivation("postal_code"), 3, "substr(postal_code, 1, 2)", verifier())

    assert new_claim_line(claim) == (
        f"{claim.id}: field:dw/sales/customers/region <- field:crm/public/customer/postal_code (transformation)"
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
                outcome="upheld",
                claim=region_claim().id,
                producer=verifier(),
                recorded=recorded(),
                method=Method.stated,
            ),
            Rejected(
                outcome="rejected",
                claim=key_claim().id,
                producer=verifier(),
                recorded=recorded(),
                reason=Reason.wrong_thing,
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


def test_verifier_cannot_uphold_by_reproduction() -> None:
    """
    Arrange: an upheld judgment whose method is the one the comparison script uses.
    Act: parse it as a judgment.
    Assert: parsing fails, because only the script reproduces.
    """
    with pytest.raises(ValidationError, match="method"):
        judgments([{"outcome": "upheld", "claim": region_claim().id, "method": "reproduced"}])


def steward() -> Person:
    return Person(kind="person", name="steward")


def decide(payloads: list[Payload]) -> Judged | Refused:
    """The atlas holds the two claims of the unit."""
    return record_verdicts(judgments(payloads), {region_claim().id, key_claim().id}, steward(), recorded())


def test_person_decides_on_any_claim_of_the_atlas() -> None:
    """
    Arrange: an atlas with two claims, and a person who rejects one with the other as its replacement.
    Act: record the person's judgments.
    Assert: the judgment becomes a verdict by the person.
    """
    result = decide(
        [{"outcome": "rejected", "claim": key_claim().id, "reason": "wrong_detail", "replacement": region_claim().id}]
    )

    assert result == Judged(
        (
            Rejected(
                outcome="rejected",
                claim=key_claim().id,
                producer=steward(),
                recorded=recorded(),
                reason=Reason.wrong_detail,
                replacement=region_claim().id,
            ),
        )
    )


@pytest.mark.parametrize(
    ("payloads", "problem"),
    [
        pytest.param(
            [{"outcome": "upheld", "claim": "c-0000000000000000", "method": "stated"}],
            "judgments.0: c-0000000000000000 is not a claim of the atlas",
            id="an unknown claim id",
        ),
        pytest.param(
            [
                {
                    "outcome": "rejected",
                    "claim": key_claim().id,
                    "reason": "not_stated",
                    "replacement": "c-0000000000000000",
                }
            ],
            "judgments.0: replacement c-0000000000000000 is not a claim of the atlas",
            id="an unknown replacement",
        ),
        pytest.param(
            [
                {"outcome": "upheld", "claim": key_claim().id, "method": "stated"},
                {"outcome": "rejected", "claim": key_claim().id, "reason": "not_stated"},
            ],
            f"{key_claim().id} has 2 judgments, it needs one",
            id="two judgments of one claim",
        ),
    ],
)
def test_person_judgments_with_one_problem_are_refused_whole(payloads: list[Payload], problem: str) -> None:
    """
    Arrange: a person's judgments that break the boundary in one way.
    Act: record them.
    Assert: they are refused and the only problem says what to correct.
    """
    assert decide(payloads) == Refused((problem,))
