import json
import re
from dataclasses import dataclass
from pathlib import Path

import pytest
from sqlalchemy import func, select

from agent_skills_mcp.atlas import orm
from tests.atlas_db import Atlases, locate_project
from tests.atlas_payloads import Payload
from tests.conftest import ToolCaller
from tests.test_atlas_build_tools import refusal, task_id_of
from tests.test_atlas_open_forms import claimed_extract, declare, found, planned_shop
from tests.test_atlas_open_homes import containers, related
from tests.test_atlas_open_lists import exported_entities


@dataclass(frozen=True)
class Audit:
    """The keys of an audit specification, an audit action in it and an audit detail in the action."""

    specification: str = "audit_specification:login_audit"
    action: str = "audit_action:failed_login"
    detail: str = "audit_detail:failed_login_source"


@pytest.fixture
def audit() -> Audit:
    return Audit()


def shop(call_tool: ToolCaller, tmp_path: Path) -> dict[str, object]:
    """The shop with its catalog and an extract task to claim. Returns the base arguments."""
    base: dict[str, object] = {"project": locate_project(call_tool, tmp_path)}
    planned_shop(call_tool, base, tmp_path)
    return base


def submitted(call_tool: ToolCaller, base: dict[str, object], statements: list[Payload]) -> str:
    """Claim the extract task and submit each statement as a finding."""
    return call_tool(
        "atlas_submit_findings",
        {
            **base,
            "task_id": task_id_of(claimed_extract(call_tool, base)),
            "findings": [found(statement, 1, "select id") for statement in statements],
        },
    )


def refused_lines(call_tool: ToolCaller, name: str, arguments: dict[str, object]) -> list[str]:
    """The problem lines of a refusal."""
    return [line for line in refusal(call_tool, name, arguments).splitlines() if line.startswith("- ")]


def homes_in_export(call_tool: ToolCaller, archive: Path) -> set[frozenset[str]]:
    """Export the atlas, check that it passes validation, and give each pair of an open element and its home."""
    return {
        frozenset({key, link.unique_attributes["qualifiedName"]})
        for key, entity in exported_entities(call_tool, archive).items()
        for link in related(entity)
        if link.relationship_type == "dataatlas_open_element_home"
    }


def listed(archive: Path) -> list[dict[str, object]]:
    """The statements that the export left out."""
    text = archive.with_name(f"{archive.name}.not-exported.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def home_chains(call_tool: ToolCaller, base: dict[str, object]) -> list[str]:
    """The lines of the part of the gap report that names the chains of homes that return to their start."""
    lines = call_tool("atlas_export_gaps", base).splitlines()
    header = "chains of homes that return to their start, each with the keys of its open elements:"
    if header not in lines:
        return []
    after = lines[lines.index(header) + 1 :]
    return [
        line.strip() for line in after[: next((at for at, line in enumerate(after) if not line.startswith("  ")), None)]
    ]


def rule_keys(call_tool: ToolCaller, base: dict[str, object], key: str) -> set[str]:
    """The keys of the rules that reach the thing."""
    return set(
        re.findall(r"^(rule:\S+) (?:required|holds)$", call_tool("atlas_rules", {**base, "key": key}), re.MULTILINE)
    )


def a_cycle(first: str, second: str) -> list[Payload]:
    return [
        {"kind": "open_element", "ref": first, "home": second},
        {"kind": "open_element", "ref": second, "home": first},
    ]


def test_an_open_element_holds_an_open_element_that_holds_another(
    tmp_path: Path, call_tool: ToolCaller, audit: Audit
) -> None:
    """
    Arrange: the shop with its catalog.
    Act: an extractor declares a specification in the system, an action in the specification and a detail in the
    action.
    Assert: each is recorded with its home as the container of its thing; the lookup of the specification lists the
    action, and the lookup of the action shows its home and lists the detail; a search within the system finds the
    detail through its chain of homes; the export passes validation and links each home to its element.
    """
    base = shop(call_tool, tmp_path)

    answer = submitted(
        call_tool,
        base,
        [
            {"kind": "open_element", "ref": "audit specification:Login Audit", "home": "system:shop"},
            {"kind": "open_element", "ref": "audit action:Failed Login", "home": "audit specification:Login Audit"},
            {"kind": "open_element", "ref": "audit detail:Failed Login Source", "home": audit.action},
        ],
    )
    held = containers(tmp_path)
    specification = call_tool("atlas_about", {**base, "key": audit.specification})
    action = call_tool("atlas_about", {**base, "key": audit.action})
    within = call_tool("atlas_find", {**base, "text": "failed login source", "within": "system:shop"})
    homes = homes_in_export(call_tool, tmp_path / "atlas.zip")

    assert answer.startswith("Accepted 3 new claims")
    assert (held[audit.specification], held[audit.action], held[audit.detail]) == (
        "system:shop",
        audit.specification,
        audit.action,
    )
    assert audit.action in specification
    assert f"{audit.action} is in {audit.specification}" in action
    assert audit.detail in action
    assert within.startswith(f"{audit.detail} |")
    assert homes == {
        frozenset({audit.specification, "system:shop"}),
        frozenset({audit.action, audit.specification}),
        frozenset({audit.detail, audit.action}),
    }


def test_the_rules_of_a_nested_element_include_the_rules_of_its_chain_of_homes(
    tmp_path: Path, call_tool: ToolCaller, audit: Audit
) -> None:
    """
    Arrange: the shop with a specification in a dataset, an action in the specification and a detail in the action;
    a rule on the system, a rule on that dataset and a rule on another dataset.
    Act: list the rules of the detail and of the dataset.
    Assert: the detail has the rules of the dataset: the rules of the system and of the dataset, not the rule of
    the other dataset.
    """
    base = shop(call_tool, tmp_path)
    customer, active = "dataset:shop/crm/customer", "dataset:shop/crm/active_customer"
    statements: list[Payload] = [
        {"kind": "open_element", "ref": audit.specification, "home": customer},
        {"kind": "open_element", "ref": audit.action, "home": audit.specification},
        {"kind": "open_element", "ref": audit.detail, "home": audit.action},
    ]
    for rule, scope in (("audited", "system:shop"), ("masked", customer), ("current", active)):
        statements.append({"kind": "rule", "ref": f"rule:{rule}", "description": f"The data is {rule}."})
        statements.append({"kind": "rule_scope", "rule": f"rule:{rule}", "scope": scope, "status": "required"})
    declare(call_tool, base, statements)

    detail = rule_keys(call_tool, base, audit.detail)

    assert detail == rule_keys(call_tool, base, customer)
    assert {"rule:audited", "rule:masked"} <= detail
    assert "rule:current" not in detail


def test_a_person_declares_an_open_element_in_an_open_element(
    tmp_path: Path, call_tool: ToolCaller, audit: Audit
) -> None:
    """
    Arrange: the shop with its catalog.
    Act: a user declares a specification without a home and an action in it, in one call.
    Assert: both are recorded, and the action has the specification as its container.
    """
    base = shop(call_tool, tmp_path)

    answer = declare(
        call_tool,
        base,
        [
            {"kind": "open_element", "ref": audit.specification},
            {"kind": "open_element", "ref": audit.action, "home": audit.specification},
        ],
    )

    assert answer.startswith("Recorded 2 claims")
    assert containers(tmp_path)[audit.action] == audit.specification


def own_home_problem(key: str) -> str:
    return (
        f"{key} is its own home: an element is never its own home. Give the system, namespace, dataset, process or "
        "other open element that holds it, or no home"
    )


def test_an_open_element_that_is_its_own_home_is_refused_in_a_declaration(
    tmp_path: Path, call_tool: ToolCaller, audit: Audit
) -> None:
    """
    Arrange: the shop with its catalog.
    Act: a user declares an open element whose home is the element itself, written in another spelling.
    Assert: the declaration is refused with one problem that says that an element is never its own home.
    """
    base = shop(call_tool, tmp_path)

    lines = refused_lines(
        call_tool,
        "atlas_declare",
        {
            **base,
            "statements": [
                {"kind": "open_element", "ref": audit.specification, "home": "audit specification:login audit"}
            ],
            "origin": "user",
            "content": "A specification.",
            "agent": "claude",
            "model": "opus",
        },
    )

    assert lines == [f"- statements.0.open_element: {own_home_problem(audit.specification)}"]


def test_an_open_element_that_is_its_own_home_is_refused_in_a_submission(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop with its catalog and an extract task.
    Act: an extractor submits an open element whose home is the element itself, written in another spelling.
    Assert: the finding is refused with one problem that says that an element is never its own home.
    """
    base = shop(call_tool, tmp_path)
    statement: Payload = {"kind": "open_element", "ref": "Audit Spec:Login Audit", "home": "audit_spec:login-audit"}

    lines = refused_lines(
        call_tool,
        "atlas_submit_findings",
        {
            **base,
            "task_id": task_id_of(claimed_extract(call_tool, base)),
            "findings": [found(statement, 1, "select id")],
        },
    )

    assert lines == [f"- findings.0.statement.open_element: {own_home_problem('audit_spec:login_audit')}"]


def test_a_chain_of_homes_that_returns_ends_in_each_lookup_and_has_no_home_in_the_export(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with its catalog; a user declares an element A without a home, an element B in A, and an
    element C in A.
    Act: a second call declares A in B.
    Assert: the store keeps both claims, so the thing rows of A and B hold each other; the lookups of A and B, a
    search within A and the rules of C answer; the export passes validation, gives A and B no home, keeps the home
    of C and leaves out no statement; the gap report names the chain once.
    """
    first, second, third = "piece:a", "piece:b", "piece:c"
    base = shop(call_tool, tmp_path)
    declare(
        call_tool,
        base,
        [
            {"kind": "open_element", "ref": first},
            {"kind": "open_element", "ref": second, "home": first},
            {"kind": "open_element", "ref": third, "home": first},
        ],
    )

    closing = declare(call_tool, base, [{"kind": "open_element", "ref": first, "home": second}])
    held = containers(tmp_path)
    about_first = call_tool("atlas_about", {**base, "key": first})
    about_second = call_tool("atlas_about", {**base, "key": second})
    within = call_tool("atlas_find", {**base, "text": "piece", "within": first})
    rules = call_tool("atlas_rules", {**base, "key": third})
    homes = homes_in_export(call_tool, tmp_path / "atlas.zip")

    assert closing.startswith("Recorded 1 claim")
    assert (held[first], held[second], held[third]) == (second, first, first)
    assert f"{first} is in {second}" in about_first
    assert f"{second} is in {first}" in about_second
    assert {line.split(" |")[0] for line in within.splitlines()} >= {second, third}
    assert rules == f"No rule reaches {third}."
    assert homes == {frozenset({third, first})}
    assert listed(tmp_path / "atlas.zip") == []
    assert home_chains(call_tool, base) == [f"{first}, {second}"]


def test_a_chain_of_homes_that_returns_inside_one_declaration_call(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop with its catalog.
    Act: a user declares A in B and B in A in one call.
    Assert: both are recorded; the export gives neither a home, and the gap report names the chain.
    """
    base = shop(call_tool, tmp_path)

    answer = declare(call_tool, base, a_cycle("piece:a", "piece:b"))

    assert answer.startswith("Recorded 2 claims")
    assert homes_in_export(call_tool, tmp_path / "atlas.zip") == set()
    assert home_chains(call_tool, base) == ["piece:a, piece:b"]


def test_a_chain_of_homes_that_returns_inside_one_submission(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop with its catalog and an extract task.
    Act: an extractor declares A in B and B in A in one submission.
    Assert: both are accepted, each thing row holds the other; the export gives neither a home, and the gap report
    names the chain.
    """
    base = shop(call_tool, tmp_path)

    answer = submitted(call_tool, base, a_cycle("piece:a", "piece:b"))
    held = containers(tmp_path)

    assert answer.startswith("Accepted 2 new claims")
    assert (held["piece:a"], held["piece:b"]) == ("piece:b", "piece:a")
    assert homes_in_export(call_tool, tmp_path / "atlas.zip") == set()
    assert home_chains(call_tool, base) == ["piece:a, piece:b"]


def test_a_chain_of_three_that_returns_keeps_the_home_of_a_member_outside(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with its catalog; a user declares A, B in A, C in B and D in A.
    Act: a second call declares A in C.
    Assert: the export gives A, B and C no home and keeps D in A; it leaves out no statement; the gap report names
    the chain of three once.
    """
    base = shop(call_tool, tmp_path)
    declare(
        call_tool,
        base,
        [
            {"kind": "open_element", "ref": "piece:a"},
            {"kind": "open_element", "ref": "piece:b", "home": "piece:a"},
            {"kind": "open_element", "ref": "piece:c", "home": "piece:b"},
            {"kind": "open_element", "ref": "piece:d", "home": "piece:a"},
        ],
    )

    declare(call_tool, base, [{"kind": "open_element", "ref": "piece:a", "home": "piece:c"}])

    assert homes_in_export(call_tool, tmp_path / "atlas.zip") == {frozenset({"piece:d", "piece:a"})}
    assert listed(tmp_path / "atlas.zip") == []
    assert home_chains(call_tool, base) == ["piece:a, piece:b, piece:c"]


def test_a_claim_whose_name_loses_and_whose_home_closes_a_chain_stays_in_the_export(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with its catalog; a user declares A with a name and B in A.
    Act: a second call declares A with another name, in B; then the user upholds the first name, a later decision.
    Assert: the export keeps the first name and gives A no home; the claim of the second call stays in the export
    as support of A: its evidence entity is in the archive, and no statement is left out.
    """
    base = shop(call_tool, tmp_path)
    declare(
        call_tool,
        base,
        [
            {"kind": "open_element", "ref": "piece:a", "name": "First"},
            {"kind": "open_element", "ref": "piece:b", "home": "piece:a"},
        ],
    )

    declare(call_tool, base, [{"kind": "open_element", "ref": "piece:a", "name": "Second", "home": "piece:b"}])
    with Atlases() as atlases, atlases.open(tmp_path).reader.connect() as connection:
        first = connection.scalar(select(orm.Name.claim).where(orm.Name.name == "First"))
    upheld = {"outcome": "upheld", "claim": first, "method": "stated"}
    call_tool("atlas_record_verdicts", {**base, "judgments": [upheld], "person": "jane-doe"})
    archive = tmp_path / "atlas.zip"
    entities = exported_entities(call_tool, archive)
    with Atlases() as atlases, atlases.open(tmp_path).reader.connect() as connection:
        claims = set(connection.scalars(select(orm.Claim.id).where(orm.Claim.kind == "open_element")))

    assert entities["piece:a"].attributes["name"] == "First"
    assert not any(link.relationship_type == "dataatlas_open_element_home" for link in related(entities["piece:a"]))
    assert claims <= set(entities)
    assert listed(archive) == []


def test_two_homes_of_one_element_give_the_thing_row_and_the_export_one_home(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with its catalog; a user declares B in the system; an extractor declares A in a dataset.
    Act: the user declares A in B.
    Assert: the thing row and the export both give B as the home of A, the home that a person stated.
    """
    base = shop(call_tool, tmp_path)
    declare(call_tool, base, [{"kind": "open_element", "ref": "piece:b", "home": "system:shop"}])
    submitted(call_tool, base, [{"kind": "open_element", "ref": "piece:a", "home": "dataset:shop/crm/customer"}])

    declare(call_tool, base, [{"kind": "open_element", "ref": "piece:a", "home": "piece:b"}])

    assert containers(tmp_path)["piece:a"] == "piece:b"
    assert homes_in_export(call_tool, tmp_path / "atlas.zip") == {
        frozenset({"piece:a", "piece:b"}),
        frozenset({"piece:b", "system:shop"}),
    }


def test_the_counts_of_the_export_add_up_to_the_claims_with_a_chain_of_homes(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with its catalog and a chain of homes that returns, declared in two calls.
    Act: export the atlas.
    Assert: the exported and the not exported statements of the answer add up to the count of claims.
    """
    base = shop(call_tool, tmp_path)
    declare(
        call_tool,
        base,
        [{"kind": "open_element", "ref": "piece:a"}, {"kind": "open_element", "ref": "piece:b", "home": "piece:a"}],
    )
    declare(call_tool, base, [{"kind": "open_element", "ref": "piece:a", "home": "piece:b"}])

    answer = call_tool("atlas_export", {"path": str(tmp_path / "atlas.zip")})
    counts = re.search(r"^statements: (\d+) exported, (\d+) not exported", answer, re.MULTILINE)
    with Atlases() as atlases, atlases.open(tmp_path).reader.connect() as connection:
        claims = connection.scalar(select(func.count()).select_from(orm.Claim))

    assert counts is not None
    assert int(counts[1]) + int(counts[2]) == claims


def test_problems_with_one_text_share_one_line(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop with its catalog and an extract task.
    Act: submit three open elements whose home is a codebase, a category whose parent is a field, then a fourth such
    open element.
    Assert: one line names the first three positions as a range and the fifth apart; the category keeps its own line
    as before; the lines keep the order of the first location of each problem.
    """
    base = shop(call_tool, tmp_path)
    in_codebase: list[Payload] = [
        {"kind": "open_element", "ref": f"checkpoint:{name}", "home": "codebase:etl"} for name in ("a", "b", "c", "d")
    ]
    statements: list[Payload] = [
        *in_codebase[:3],
        {"kind": "category", "ref": "category:g/c", "name": "C", "parent": "field:shop/crm/customer/id"},
        in_codebase[3],
    ]

    lines = refused_lines(
        call_tool,
        "atlas_submit_findings",
        {
            **base,
            "task_id": task_id_of(claimed_extract(call_tool, base)),
            "findings": [found(statement, 1, "select id") for statement in statements],
        },
    )

    assert lines == [
        "- findings.0-2.statement.open_element.home, findings.4.statement.open_element.home: must be "
        "system:<system> or namespace:<system>/<name>/... or dataset:<system>/<name>/... or "
        "process:<system or codebase key>/<name>/... or <kind>:<name>, not the key of a codebase",
        "- findings.3.statement.category.parent: must be category:<glossary>/<category>, 'category:', the name of "
        "its glossary, '/' and the name of the category, each as written, not the key of a field",
    ]


def test_two_wrong_fields_in_each_of_three_items_give_two_ranges(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: the shop with its catalog and an extract task.
    Act: submit three findings whose first and last lines are not whole numbers.
    Assert: one line names a range of the three positions for each of the two fields, in the order of the first
    location of each.
    """
    base = shop(call_tool, tmp_path)
    statement: Payload = {"kind": "open_element", "ref": "checkpoint:a"}

    lines = refused_lines(
        call_tool,
        "atlas_submit_findings",
        {
            **base,
            "task_id": task_id_of(claimed_extract(call_tool, base)),
            "findings": [
                {"statement": statement, "first_line": "one", "last_line": "two", "quote": "select id"}
                for _ in range(3)
            ],
        },
    )

    assert lines == ["- findings.0-2.first_line, findings.0-2.last_line: must be a whole number"]


def test_a_home_of_an_open_form_that_is_not_declared_names_each_kind_of_home(
    tmp_path: Path, call_tool: ToolCaller
) -> None:
    """
    Arrange: the shop with its catalog and an extract task.
    Act: submit an open element whose home is `table:shop/crm/customer`, which no claim declares.
    Assert: one problem prints the key as written, says that the home is not declared and names the key form of
    each kind of home.
    """
    base = shop(call_tool, tmp_path)

    lines = refused_lines(
        call_tool,
        "atlas_submit_findings",
        {
            **base,
            "task_id": task_id_of(claimed_extract(call_tool, base)),
            "findings": [
                found(
                    {"kind": "open_element", "ref": "checkpoint:a", "home": "table:shop/crm/customer"}, 1, "select id"
                )
            ],
        },
    )

    assert lines == [
        "- findings.0: the home table:shop/crm/customer is not declared: a home must be system:<system> or "
        "namespace:<system>/<name>/... or dataset:<system>/<name>/... or process:<system or codebase key>/<name>/... "
        "or <kind>:<name>, and its declaration comes in the same call or before"
    ]


def test_the_gap_report_names_nothing_without_a_chain_of_homes(
    tmp_path: Path, call_tool: ToolCaller, audit: Audit
) -> None:
    """
    Arrange: the shop with its catalog and an action in a specification.
    Act: read the gap report.
    Assert: it has no part for chains of homes.
    """
    base = shop(call_tool, tmp_path)
    declare(
        call_tool,
        base,
        [
            {"kind": "open_element", "ref": audit.specification},
            {"kind": "open_element", "ref": audit.action, "home": audit.specification},
        ],
    )

    assert home_chains(call_tool, base) == []
