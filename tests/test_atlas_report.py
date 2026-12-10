from collections.abc import Callable
from pathlib import Path

import pytest

from agent_skills_mcp.atlas.apache.mapping import InConflict, build_export
from agent_skills_mcp.atlas.apache.store import read_snapshot
from agent_skills_mcp.atlas.apache.typedefs import AtlasRelease
from agent_skills_mcp.atlas.claims import Claim, Method, Person, Reason, Rejected, Upheld
from tests.atlas_db import Atlases, fill
from tests.atlas_payloads import Payload, concept, dataset, field
from tests.conftest import ToolCaller, tool_caller
from tests.test_atlas_export import from_user, moment, read_in, shop
from tests.test_atlas_merges import stated
from tests.test_atlas_track_tools import refusal

type Store = tuple[list[Claim], list[Upheld | Rejected]]


def customer() -> Payload:
    return dataset("crm", "public", "customer")


def customer_copy() -> Payload:
    return dataset("crm", "public", "customer_copy")


def email() -> Payload:
    return field("crm", "public", "customer", "email")


def copy_email() -> Payload:
    return field("crm", "public", "customer_copy", "email")


def described(subject: Payload, text: str, document: str, minutes: int = 0) -> Claim:
    return read_in({"kind": "description", "subject": subject, "text": text}, document, minutes=minutes)


def typed(subject: Payload, data_type: str, document: str, minutes: int = 0) -> Claim:
    return read_in({"kind": "field", "ref": subject, "data_type": data_type}, document, minutes=minutes)


def upheld_by_person(claim: Claim) -> Upheld:
    person = Person(kind="person", name="ann")
    return Upheld(outcome="upheld", claim=claim.id, producer=person, recorded=moment(1), method=Method.stated)


def rejected_by_person(claim: Claim) -> Rejected:
    person = Person(kind="person", name="ann")
    return Rejected(outcome="rejected", claim=claim.id, producer=person, recorded=moment(1), reason=Reason.not_stated)


def two_descriptions() -> tuple[Claim, Claim]:
    """Two descriptions of the customer table in different words, from two sources; the one in code is earlier."""
    return (
        described(customer(), "Each customer.", "etl/copy.py", minutes=-5),
        described(customer(), "Every buyer of the shop.", "docs/tables.md"),
    )


def store_of_two_descriptions() -> Store:
    return [*shop(), *two_descriptions()], []


def two_data_types(subject: Payload) -> tuple[Claim, Claim]:
    """Two data types of one field, from two sources; the one in code is earlier."""
    return (
        typed(subject, "text", "etl/copy.py", minutes=-5),
        typed(subject, "varchar(80)", "docs/tables.md"),
    )


def store_of_two_data_types() -> Store:
    return [*shop(), *two_data_types(email())], []


def store_of_a_concept_with_two_definitions() -> Store:
    churn = concept("churn")
    return [
        *shop(),
        read_in({"kind": "concept", "ref": churn, "name": "churn", "definition": "A customer who left."}, "a.md"),
        read_in({"kind": "concept", "ref": churn, "name": "churn", "definition": "An ended subscription."}, "b.md"),
    ], []


def store_of_a_merge() -> Store:
    return [
        *shop(),
        from_user({"kind": "same_as", "merged": customer_copy(), "kept": customer()}),
        described(customer(), "Each customer.", "etl/copy.py"),
        described(customer_copy(), "A copy of each customer.", "etl/load.py"),
    ], []


def store_of_a_merge_without_effect() -> Store:
    """A same-as of two classifications, which is never merged."""
    return [
        *shop(),
        from_user({"kind": "classification", "ref": "classification:pii", "name": "PII", "description": "Personal."}),
        from_user(
            {"kind": "classification", "ref": "classification:personal", "name": "Personal", "description": "Personal."}
        ),
        from_user({"kind": "same_as", "merged": "classification:pii", "kept": "classification:personal"}),
    ], []


def report(data_dir: Path, call_tool: ToolCaller, store: Store) -> list[str]:
    claims, verdicts = store
    fill(data_dir, claims, verdicts)
    return call_tool("atlas_report", {}).splitlines()


def test_an_empty_atlas_is_refused(call_tool: ToolCaller) -> None:
    """
    Arrange: no atlas.
    Act: ask for the report.
    Assert: refused, saying that the atlas has no claims.
    """
    assert "has no claims" in refusal(call_tool, "atlas_report", {})


def test_an_atlas_without_two_values_of_a_field_has_no_conflict(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: an atlas of the shop, where no single-valued field has two values.
    Act: ask for the report.
    Assert: the one line says there is no conflict.
    """
    lines = report(data_dir, call_tool, (shop(), []))

    assert lines == [
        "no conflict: no single-valued field has two values, and the export leaves no statement out because of a "
        "conflict"
    ]


def test_two_data_types_give_a_question_with_the_value_that_lookups_show_first(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop and two data types of the email field of the customer table, from two sources.
    Act: ask for the report, and look up the field.
    Assert: one question; its selected value is the data type that the lookup shows first; the other value names
    the step that decided; both lines show their claim id and citation.
    """
    earlier, later = two_data_types(email())

    lines = report(data_dir, call_tool, store_of_two_data_types())
    about = call_tool("atlas_about", {"key": "field:crm/public/customer/email"})

    assert lines[0] == (
        "conflicts: 1 without a decision of a person, 0 descriptions with more than one wording, 0 decided by a "
        "person, 0 other statements not exported because of a conflict"
    )
    assert lines[1].startswith("without a decision of a person, the most mentioned element first.")
    assert lines[2].startswith("field field:crm/public/customer/email (")
    assert lines[3].startswith("  selected: declared field:crm/public/customer/email (text) | ")
    assert lines[4].startswith("  not selected (time): declared field:crm/public/customer/email (varchar(80)) | ")
    assert about.index("email (text)") < about.index("email (varchar(80))")
    assert f"{earlier.id} " in lines[3]
    assert "etl/copy.py@" in lines[3]
    assert f"{later.id} " in lines[4]
    assert "docs/tables.md@" in lines[4]
    assert len(lines) == 5


def test_two_descriptions_give_no_question_and_one_entry_in_the_part_of_wordings(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop and two descriptions of the customer table in different words, from two sources.
    Act: ask for the report, and look up the table.
    Assert: no question; one entry in the part of descriptions with more than one wording, whose header says that
    no decision is necessary and how to choose another wording; its selected value is the description that the
    lookup shows first, and the other value names the step that decided.
    """
    earlier, later = two_descriptions()

    lines = report(data_dir, call_tool, store_of_two_descriptions())
    about = call_tool("atlas_about", {"key": "dataset:crm/public/customer"})

    assert lines[0] == (
        "conflicts: 0 without a decision of a person, 1 descriptions with more than one wording, 0 decided by a "
        "person, 0 other statements not exported because of a conflict"
    )
    assert lines[1].startswith("descriptions with more than one wording, without a decision of a person,")
    assert "shows and exports the selected wording" in lines[1]
    assert "no decision is necessary" in lines[1]
    assert "uphold its claim with atlas_record_verdicts" in lines[1]
    assert lines[2].startswith("description dataset:crm/public/customer (")
    assert lines[3].startswith(f"  selected: dataset:crm/public/customer: Each customer. | {earlier.id} ")
    assert lines[4].startswith(
        f"  not selected (time): dataset:crm/public/customer: Every buyer of the shop. | {later.id} "
    )
    assert about.index("Each customer.") < about.index("Every buyer of the shop.")
    assert len(lines) == 5


@pytest.mark.parametrize(
    ("first", "second", "header"),
    [
        (
            {"kind": "usage", "concept": concept("customer"), "text": "In each invoice."},
            {"kind": "usage", "concept": concept("customer"), "text": "On every order."},
            "usage concept:customer (",
        ),
        (
            {
                "kind": "open_relation",
                "subject": dataset("crm", "public", "customer"),
                "relation": "feeds",
                "other": dataset("crm", "public", "customer_copy"),
                "description": "Each night.",
            },
            {
                "kind": "open_relation",
                "subject": dataset("crm", "public", "customer"),
                "relation": "feeds",
                "other": dataset("crm", "public", "customer_copy"),
                "description": "By a nightly copy.",
            },
            "open_relation dataset:crm/public/customer feeds dataset:crm/public/customer_copy (",
        ),
    ],
)
def test_two_usages_or_two_descriptions_of_an_open_relation_are_a_wording_conflict(
    data_dir: Path, call_tool: ToolCaller, first: Payload, second: Payload, header: str
) -> None:
    """
    Arrange: the shop and two statements in different words of the usage of a concept, or of the description of
    an open relation.
    Act: ask for the report.
    Assert: no question; one entry in the part of descriptions with more than one wording.
    """
    claims = [*shop(), read_in(first, "etl/copy.py", minutes=-5), read_in(second, "docs/tables.md")]

    lines = report(data_dir, call_tool, (claims, []))

    assert lines[0].startswith(
        "conflicts: 0 without a decision of a person, 1 descriptions with more than one wording, "
    )
    assert lines[1].startswith("descriptions with more than one wording, ")
    assert lines[2].startswith(header)
    assert len(lines) == 5


def test_the_count_line_counts_the_questions_and_the_descriptions_apart(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop, two data types of the email field and two descriptions of the customer table.
    Act: ask for the report.
    Assert: the count line gives one question and one description with more than one wording.
    """
    lines = report(data_dir, call_tool, ([*shop(), *two_data_types(email()), *two_descriptions()], []))

    assert lines[0] == (
        "conflicts: 1 without a decision of a person, 1 descriptions with more than one wording, 0 decided by a "
        "person, 0 other statements not exported because of a conflict"
    )


def test_the_question_comes_before_a_description_that_more_claims_mention(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop, two data types of the email field, and two descriptions and a name of the copy table, so
    that more claims mention the copy table than the email field.
    Act: ask for the report.
    Assert: the part of questions, with the field, comes before the part of descriptions, with the copy table.
    """
    claims = [
        *shop(),
        *two_data_types(email()),
        described(customer_copy(), "A copy.", "etl/copy.py"),
        described(customer_copy(), "The copy of each customer.", "docs/tables.md"),
        read_in({"kind": "name", "subject": customer_copy(), "name": "clients"}, "etl/copy.py"),
    ]

    lines = report(data_dir, call_tool, (claims, []))

    question = lines.index(next(line for line in lines if line.startswith("field field:crm/public/customer/email (")))
    wording = lines.index(
        next(line for line in lines if line.startswith("description dataset:crm/public/customer_copy ("))
    )
    assert lines[question - 1].startswith("without a decision of a person, ")
    assert lines[wording - 1].startswith("descriptions with more than one wording, ")
    assert question < wording
    assert int(lines[wording].split("(")[1].split()[0]) > int(lines[question].split("(")[1].split()[0])


def test_two_claims_of_the_same_words_are_no_conflict(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop and two descriptions of the customer table in the same words, from two sources.
    Act: ask for the report.
    Assert: no conflict.
    """
    claims = [
        *shop(),
        described(customer(), "Each customer.", "etl/copy.py"),
        described(customer(), "Each customer.", "docs/tables.md"),
    ]

    lines = report(data_dir, call_tool, (claims, []))

    assert lines[0].startswith("no conflict: ")


def test_a_value_that_a_person_upheld_is_selected_and_decided_by_a_person(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop and two descriptions of the customer table; a person upholds the one that the order does not
    select.
    Act: ask for the report.
    Assert: the conflict is in the part decided by a person, not in the part of descriptions with more than one
    wording, and the upheld value is selected.
    """
    earlier, later = two_descriptions()

    lines = report(data_dir, call_tool, ([*shop(), earlier, later], [upheld_by_person(later)]))

    assert lines[0].startswith(
        "conflicts: 0 without a decision of a person, 0 descriptions with more than one wording, 1 decided by a person, "
    )
    assert lines[1] == "decided by a person, with the values that sources state against the decision:"
    assert not any(line.startswith("descriptions with more than one wording") for line in lines)
    assert lines[3].startswith(f"  selected: dataset:crm/public/customer: Every buyer of the shop. | {later.id} ")
    assert lines[4].startswith("  not selected (person): ")


def test_of_two_values_that_the_user_states_the_later_is_selected_at_the_step_decision(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop and two descriptions of the customer table that the user states, one after the other.
    Act: ask for the report, and look up the table.
    Assert: the lookup shows the later value first; the conflict is in the part decided by a person, the later value
    is selected, and the other value names the step decision.
    """
    earlier = stated({"kind": "description", "subject": customer(), "text": "Each customer."}, 1, origin="user")
    later = stated({"kind": "description", "subject": customer(), "text": "Every buyer."}, 2, origin="user")

    lines = report(data_dir, call_tool, ([*shop(), earlier, later], []))
    about = call_tool("atlas_about", {"key": "dataset:crm/public/customer"})

    assert about.index("Every buyer.") < about.index("Each customer.")
    assert lines[0].startswith(
        "conflicts: 0 without a decision of a person, 0 descriptions with more than one wording, 1 decided by a person, "
    )
    assert lines[3].startswith(f"  selected: dataset:crm/public/customer: Every buyer. | {later.id} ")
    assert lines[4].startswith(
        f"  not selected (decision): dataset:crm/public/customer: Each customer. | {earlier.id} "
    )


def test_a_rejected_claim_takes_no_part_in_a_conflict(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop and two descriptions of the customer table; a person rejects one.
    Act: ask for the report.
    Assert: no conflict.
    """
    earlier, later = two_descriptions()

    lines = report(data_dir, call_tool, ([*shop(), earlier, later], [rejected_by_person(later)]))

    assert lines[0].startswith("no conflict: ")


def test_the_element_that_more_claims_mention_comes_first_then_the_smaller_field(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with two data types of the email field of each of its two tables; then the same with a
    description of the field of the copy, so that more claims mention it.
    Act: ask for the report of each.
    Assert: with equal counts, the field of the customer table, the smaller identity, comes first; with the
    description, the field of the copy comes first.
    """
    data_types = [*two_data_types(email()), *two_data_types(copy_email())]
    noted = described(copy_email(), "The mail address.", "etl/copy.py")

    equal = report(data_dir / "equal", call_tool_of(data_dir / "equal"), ([*shop(), *data_types], []))
    more = report(data_dir / "more", call_tool_of(data_dir / "more"), ([*shop(), *data_types, noted], []))

    headers = [line for line in equal if line.startswith("field ")]
    assert headers == [
        "field field:crm/public/customer/email (0 statements mention field:crm/public/customer/email)",
        "field field:crm/public/customer_copy/email (0 statements mention field:crm/public/customer_copy/email)",
    ]
    assert [line for line in more if line.startswith("field ")] == [
        "field field:crm/public/customer_copy/email (1 statement mention field:crm/public/customer_copy/email)",
        "field field:crm/public/customer/email (0 statements mention field:crm/public/customer/email)",
    ]


def call_tool_of(data_dir: Path) -> ToolCaller:
    data_dir.mkdir()
    (data_dir / "settings.yaml").write_text("vexicon: false\n")
    return tool_caller(data_dir)


def test_a_concept_declared_with_two_definitions_gives_one_conflict(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop and a concept declared twice with one name and two definitions.
    Act: ask for the report.
    Assert: one conflict, of the definition, in the part of descriptions with more than one wording, and no other
    entry.
    """
    claims, _ = store_of_a_concept_with_two_definitions()

    lines = report(data_dir, call_tool, store_of_a_concept_with_two_definitions())

    assert lines[0] == (
        "conflicts: 0 without a decision of a person, 1 descriptions with more than one wording, 0 decided by a "
        "person, 0 other statements not exported because of a conflict"
    )
    assert lines[1].startswith("descriptions with more than one wording, ")
    assert lines[2].startswith("concept concept:churn definition (")
    assert all(claim.id not in "\n".join(lines[5:]) for claim in claims[-2:])
    assert len(lines) == 5


def test_two_descriptions_of_merged_elements_give_one_conflict_under_the_kept_key(
    data_dir: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop; the copy table is the same as the customer table; each has a description in other words.
    Act: ask for the report.
    Assert: one conflict, of the description of the kept customer table.
    """
    lines = report(data_dir, call_tool, store_of_a_merge())

    assert lines[0].startswith(
        "conflicts: 0 without a decision of a person, 1 descriptions with more than one wording, 0 decided by a person, "
    )
    assert lines[2].startswith("description dataset:crm/public/customer (")
    assert "A copy of each customer." in "\n".join(lines[3:])
    assert len(lines) == 5


def test_a_same_as_that_joins_nothing_is_an_other_entry(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop, two classifications and a same-as of them, which joins nothing.
    Act: ask for the report.
    Assert: one other entry, which says that the merge joins nothing and why.
    """
    lines = report(data_dir, call_tool, store_of_a_merge_without_effect())

    assert lines[0] == (
        "conflicts: 0 without a decision of a person, 0 descriptions with more than one wording, 0 decided by a "
        "person, 1 other statements not exported because of a conflict"
    )
    assert lines[1] == "other statements not exported because of a conflict:"
    assert lines[2].startswith("  classification:pii is the same as classification:personal: the merge joins nothing: ")
    assert "the merge joins nothing: classifications | " in lines[2]
    assert len(lines) == 3


@pytest.mark.parametrize(
    "store",
    [
        store_of_two_descriptions,
        store_of_two_data_types,
        store_of_a_concept_with_two_definitions,
        store_of_a_merge,
        store_of_a_merge_without_effect,
    ],
)
def test_the_report_names_each_claim_that_the_export_leaves_out_for_a_conflict(
    data_dir: Path, call_tool: ToolCaller, store: Callable[[], Store]
) -> None:
    """
    Arrange: a store with a conflict.
    Act: ask for the report, and build the export of the store.
    Assert: each claim id of a conflict entry of the export is in the report.
    """
    text = "\n".join(report(data_dir, call_tool, store()))
    with Atlases() as atlases, atlases.open(data_dir).reader.begin() as connection:
        export = build_export(read_snapshot(connection), AtlasRelease())

    in_conflict = [entry.claim for entry in export.not_exported if isinstance(entry, InConflict)]
    assert [claim for claim in in_conflict if claim not in text] == []


def test_the_report_of_a_store_is_the_same_on_two_calls(data_dir: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a store with a conflict of merged elements.
    Act: ask for the report twice.
    Assert: the two texts are equal.
    """
    first = report(data_dir, call_tool, store_of_a_merge())

    assert call_tool("atlas_report", {}).splitlines() == first
