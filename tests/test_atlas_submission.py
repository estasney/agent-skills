from dataclasses import replace
from datetime import UTC, datetime

import pytest
from pydantic import TypeAdapter, ValidationError

from agent_skills_mcp.atlas.boundary import validation_problems
from agent_skills_mcp.atlas.claims import Agent, Passage
from agent_skills_mcp.atlas.glossary import GlossaryGrounding
from agent_skills_mcp.atlas.refs import SystemRef, key_of
from agent_skills_mcp.atlas.statements import ProcessDeclaration, RuleScope
from agent_skills_mcp.atlas.submission import (
    Checked,
    Extraction,
    Finding,
    Grounding,
    RuleExpression,
    Standing,
    Transcript,
    accept_extraction,
)
from agent_skills_mcp.atlas.units import SourceUnit
from tests.atlas_payloads import Payload, category, concept, dataset, field, process, rule_scope, system


def load_script() -> SourceUnit:
    return SourceUnit(
        document="dw/jobs/load_customers.sql",
        revision="3f2c1d9",
        first_line=1,
        lines=(
            "insert into sales.customers (customer_key, region)",
            "select customer_id,",
            "       substr(postal_code, 1, 2)",
            "from crm.public.customer",
            "where deleted_at is null",
        ),
    )


def declared() -> set[str]:
    return {
        "dataset:dw/sales/customers",
        "field:dw/sales/customers/customer_key",
        "field:dw/sales/customers/region",
        "dataset:crm/public/customer",
        "field:crm/public/customer/customer_id",
        "field:crm/public/customer/postal_code",
        "concept:customer",
        "rule:exclude-deleted",
        "system:dw",
        "process:system:dw/jobs/load_customers",
    }


def no_glossaries() -> GlossaryGrounding:
    """An atlas without categories, glossary statements or concepts."""
    return GlossaryGrounding(
        parents={}, stated_glossaries={}, home_glossaries={}, default_glossary="glossary:shop-0000"
    )


def soft_delete(held_scopes: tuple[RuleScope, ...] = ()) -> Grounding:
    """The atlas requires the rule exclude-deleted on the source table crm/public/customer."""
    return Grounding(
        declared=declared(),
        required_rules={"dataset:crm/public/customer": (RuleExpression("rule:exclude-deleted", "deleted_at is null"),)},
        rules_in_scope={},
        held_scopes=held_scopes,
        glossaries=no_glossaries(),
        repo_system=None,
        standing=Standing(in_force=frozenset(), out_of_force={}, out_of_force_ids={}),
        codebases_of_others=frozenset(),
        transcript=None,
        rendering=False,
    )


def region_finding() -> Payload:
    return {
        "statement": {
            "kind": "derivation",
            "target": field("dw", "sales", "customers", "region"),
            "source": field("crm", "public", "customer", "postal_code"),
            "transformation": "transformation",
            "expression": "substr(postal_code, 1, 2)",
        },
        "first_line": 3,
        "last_line": 3,
        "quote": "substr(postal_code, 1, 2)",
    }


def by_position(findings: list[Payload]) -> dict[int, Finding]:
    return dict(enumerate(Extraction.model_validate({"findings": findings}).findings))


def submit(findings: list[Payload], grounding: Grounding | None = None) -> Checked:
    """Without a grounding, the atlas declares the things of `declared` and requires no rule."""
    return accept_extraction(
        by_position(findings),
        load_script(),
        Grounding(
            declared=declared(),
            required_rules={},
            rules_in_scope={},
            held_scopes=(),
            glossaries=no_glossaries(),
            repo_system=None,
            standing=Standing(in_force=frozenset(), out_of_force={}, out_of_force_ids={}),
            codebases_of_others=frozenset(),
            transcript=None,
            rendering=False,
        )
        if grounding is None
        else grounding,
        Agent(kind="agent", name="extractor", model="small"),
        datetime(2026, 12, 1, tzinfo=UTC),
    )


def return_of(*findings: Payload) -> list[Payload]:
    return list(findings)


def problems_of(result: Checked) -> tuple[str, ...]:
    return result.problems


def test_return_that_fits_becomes_claims_that_cite_the_unit() -> None:
    """
    Arrange: a unit of five lines, and a return with one derivation that quotes line 3.
    Act: parse the return.
    Assert: it is accepted as one claim, whose evidence is a passage of the unit at its revision.
    """
    result = submit([region_finding()])

    match result:
        case Checked(claims=(claim,), refused=()):
            assert claim.evidence == Passage(
                kind="passage",
                document="dw/jobs/load_customers.sql",
                revision="3f2c1d9",
                first_line=3,
                last_line=3,
                quote="substr(postal_code, 1, 2)",
            )
        case other:
            pytest.fail(f"expected one accepted claim, got {other}")


def test_quote_may_differ_from_the_lines_in_spacing_only() -> None:
    """
    Arrange: a return whose quote spans two lines and joins them with one space.
    Act: parse the return.
    Assert: it is accepted, because the cited lines hold the same words in the same order.
    """
    finding = {
        **region_finding(),
        "first_line": 2,
        "last_line": 3,
        "quote": "select customer_id, substr(postal_code, 1, 2)",
    }

    assert problems_of(submit([finding])) == ()


@pytest.mark.parametrize(
    ("finding", "problem"),
    [
        pytest.param(
            {**region_finding(), "note": "probably right"},
            "findings.0.note: Extra inputs are not permitted",
            id="a field outside the model",
        ),
        pytest.param(
            {
                **region_finding(),
                "statement": {"kind": "copy", "ref": concept("client")},
            },
            "findings.0.statement: Input tag 'copy' found using 'kind' does not match any of the expected tags",
            id="a statement kind that does not exist",
        ),
    ],
)
def test_finding_outside_the_form_is_refused_with_its_place(finding: Payload, problem: str) -> None:
    """
    Arrange: a finding that does not fit the form of the return.
    Act: parse the findings, as the submission tool does with its argument.
    Assert: parsing fails, and the problem line names the finding and what to correct.
    """
    with pytest.raises(ValidationError) as caught:
        Extraction.model_validate({"findings": [finding]})

    assert any(line.startswith(problem) for line in validation_problems(caught.value))


@pytest.mark.parametrize(
    ("findings", "problem"),
    [
        pytest.param(
            [{**region_finding(), "quote": "left(postal_code, 2)"}],
            "findings.0: the quote is not in lines 3-3: 'left(postal_code, 2)'",
            id="a quote that the cited lines do not hold",
        ),
        pytest.param(
            [{**region_finding(), "first_line": 9, "last_line": 12}],
            "findings.0: lines 9-12 are outside the unit, which holds lines 1-5",
            id="lines outside the unit",
        ),
        pytest.param(
            [
                {
                    "statement": {
                        "kind": "derivation",
                        "target": dataset("dw", "sales", "customers"),
                        "source": field("crm", "public", "customer", "deleted_at"),
                        "transformation": "filter",
                    },
                    "first_line": 5,
                    "last_line": 5,
                    "quote": "where deleted_at is null",
                }
            ],
            "field:crm/public/customer/deleted_at is not declared",
            id="a field that the atlas has not declared",
        ),
    ],
)
def test_finding_with_one_problem_is_refused(findings: list[Payload], problem: str) -> None:
    """
    Arrange: a return that breaks the boundary in one way.
    Act: accept the return.
    Assert: its finding is refused and the problem says what to correct.
    """
    result = submit(findings)

    assert any(problem in found for found in result.problems), result.problems
    assert (result.claims, result.refused) == ((), (0,))


def test_good_finding_beside_a_bad_one_is_accepted() -> None:
    """
    Arrange: a return with one finding that fits and one whose quote is not in the cited lines.
    Act: parse the return.
    Assert: the good finding becomes a claim, and only the bad one is refused with its problem.
    """
    bad = {**region_finding(), "quote": "left(postal_code, 2)"}

    result = submit([region_finding(), bad])

    assert [claim.statement for claim in result.claims] == [by_position([region_finding()])[0].statement]
    assert result.refused == (1,)
    assert result.problems == ("findings.1: the quote is not in lines 3-3: 'left(postal_code, 2)'",)


def test_finding_that_needs_a_refused_declaration_is_refused_with_its_cause() -> None:
    """
    Arrange: a return that declares a new field with a quote that its line does not hold, a name of that field,
    and a good derivation.
    Act: parse the return.
    Assert: the declaration is refused for its quote, the name because only the refused declaration declares the
    field, and the derivation is accepted.
    """
    new_field = field("dw", "sales", "customers", "segment")
    declaration: Payload = {
        "statement": {"kind": "field", "ref": new_field},
        "first_line": 1,
        "last_line": 1,
        "quote": "segment",
    }
    name: Payload = {
        "statement": {"kind": "name", "subject": new_field, "name": "segment"},
        "first_line": 1,
        "last_line": 1,
        "quote": "insert into sales.customers",
    }

    result = submit([declaration, name, region_finding()])

    assert result.refused == (0, 1)
    assert result.problems == (
        "findings.0: the quote is not in lines 1-1: 'segment'",
        "findings.1: field:dw/sales/customers/segment is declared only by the refused findings.0",
    )
    assert len(result.claims) == 1


def test_derivation_whose_scope_is_refused_is_refused_too() -> None:
    """
    Arrange: a source table on which a rule is required, a derivation of the target from it, and a scope of the
    rule on the target with a quote that its line does not hold.
    Act: parse the return.
    Assert: the scope is refused for its quote, then the derivation for the missing scope.
    """
    bad_scope = {**scope_finding("holds"), "quote": "deleted is null"}

    result = submit(return_of(region_finding(), bad_scope), soft_delete())

    assert result.claims == ()
    assert result.problems == ("findings.1: the quote is not in lines 5-5: 'deleted is null'", missing_scope(0))


def test_form_of_the_return_is_one_json_schema_without_authority_or_merge() -> None:
    """
    Arrange: the extraction type.
    Act: build its JSON schema, which the harness gives to the agent as the required form of its return.
    Assert: the schema offers the declarations of a system, a codebase and a concept, and no authority or merge.
    """
    schema = TypeAdapter(Extraction).json_schema()

    kinds = set(schema["$defs"]["ExtractedStatement"]["discriminator"]["mapping"])
    assert kinds.isdisjoint({"authority", "same_as"})
    assert {"system", "codebase", "concept", "derivation", "access", "meaning", "rule_scope", "gap"} <= kinds


def scope_finding(status: str) -> Payload:
    return {
        "statement": rule_scope("exclude-deleted", dataset("dw", "sales", "customers"), status),
        "first_line": 5,
        "last_line": 5,
        "quote": "where deleted_at is null",
    }


def table_finding() -> Payload:
    return {
        "statement": {
            "kind": "derivation",
            "target": dataset("dw", "sales", "customers"),
            "source": dataset("crm", "public", "customer"),
            "transformation": "transformation",
        },
        "first_line": 1,
        "last_line": 4,
        "quote": "insert into sales.customers",
    }


def missing_scope(position: int) -> str:
    return (
        f"findings.{position}: rule:exclude-deleted [deleted_at is null] is required on dataset:crm/public/customer, "
        "and dataset:dw/sales/customers derives from it: add a rule_scope of this rule on dataset:dw/sales/customers, "
        "with status holds if the process applies the rule and required if it does not"
    )


@pytest.mark.parametrize(
    "derivation", [pytest.param(region_finding(), id="field level"), pytest.param(table_finding(), id="dataset level")]
)
def test_derivation_from_a_source_with_a_required_rule_needs_a_scope_on_the_target(derivation: Payload) -> None:
    """
    Arrange: a source table on which a rule is required, and a return that derives the target table or one of its
    fields from it and states nothing about the rule on the target.
    Act: parse the return.
    Assert: it is refused with one line that names the rule, its expression, the source and the target.
    """
    assert problems_of(submit(return_of(derivation), soft_delete())) == (missing_scope(0),)


@pytest.mark.parametrize("status", ["holds", "required"])
def test_derivation_with_a_scope_of_the_rule_on_the_target_is_accepted(status: str) -> None:
    """
    Arrange: a source table on which a rule is required, and a return that derives a field of the target from it
    and states whether the rule holds or is still required on the target.
    Act: parse the return.
    Assert: it is accepted.
    """
    assert problems_of(submit(return_of(region_finding(), scope_finding(status)), soft_delete())) == ()


def test_scope_of_the_rule_that_the_atlas_holds_on_the_target_answers_the_rule() -> None:
    """
    Arrange: a source table on which a rule is required, an atlas that already holds the rule on the target, and a
    return that derives a field of the target from the source.
    Act: parse the return.
    Assert: it is accepted without a scope of its own.
    """
    held = RuleScope.model_validate(rule_scope("exclude-deleted", dataset("dw", "sales", "customers"), "holds"))

    assert problems_of(submit(return_of(region_finding()), soft_delete((held,)))) == ()


def test_undeclared_thing_gets_declared_things_of_the_same_name_as_a_suggestion() -> None:
    """
    Arrange: a return whose target field names a schema that the atlas does not hold, while the atlas declares a
    field of the same name in another schema.
    Act: parse the return.
    Assert: the problem names the finding and suggests the declared field.
    """
    finding = {
        **region_finding(),
        "statement": {
            "kind": "derivation",
            "target": field("dw", "public", "customers", "region"),
            "source": field("crm", "public", "customer", "postal_code"),
            "transformation": "transformation",
        },
    }

    assert problems_of(submit(return_of(finding))) == (
        "findings.0: field:dw/public/customers/region is not declared; "
        "declared with that name: field:dw/sales/customers/region",
    )


def test_every_problem_of_a_return_comes_back_at_once() -> None:
    """
    Arrange: a return with a quote outside its lines, a field that is not declared, and a derivation that leaves a
    required rule unanswered.
    Act: parse the return.
    Assert: all three problems come back, each with the index of its finding.
    """
    bad_quote = {**region_finding(), "quote": "left(postal_code, 2)"}
    undeclared = {
        **table_finding(),
        "statement": {
            "kind": "access",
            "process": process(system("dw"), "jobs", "load_customers"),
            "asset": dataset("crm", "public", "client"),
            "mode": "read",
        },
    }

    assert problems_of(submit(return_of(bad_quote, undeclared), soft_delete())) == (
        "findings.0: the quote is not in lines 3-3: 'left(postal_code, 2)'",
        "findings.1: dataset:crm/public/client is not declared",
        missing_scope(0),
    )


def python_job() -> SourceUnit:
    return SourceUnit(
        document="codebase:etl/jobs/load.py",
        revision="9a1b2c3",
        first_line=1,
        lines=("def load_customers():", "    run('insert into sales.customers select * from crm.customer')"),
    )


def process_declared(home: Payload, *path: str) -> Payload:
    return {
        "statement": {"kind": "process", "ref": process(home, *path)},
        "first_line": 1,
        "last_line": 1,
        "quote": "def load_customers():",
    }


@pytest.mark.parametrize(
    ("declared_process", "problems"),
    [
        pytest.param(
            process_declared({"kind": "codebase", "codebase": "etl"}, "jobs", "load.py", "load_customers"),
            (),
            id="file path and function",
        ),
        pytest.param(
            process_declared({"kind": "codebase", "codebase": "etl"}, "jobs", "load.py"),
            (),
            id="file that runs as a whole",
        ),
        pytest.param(
            process_declared(system("dw"), "sales", "load_customers"),
            (),
            id="routine in a database",
        ),
        pytest.param(
            process_declared({"kind": "codebase", "codebase": "etl"}, "load_customers"),
            (
                "findings.0: process:codebase:etl/load_customers must start with the parts of its file's path: "
                "process:codebase:etl/jobs/load.py, then the qualified name of the function or class; a routine "
                "that the file creates in a database has the system as home",
            ),
            id="function without its file",
        ),
    ],
)
def test_process_in_code_is_named_by_its_file_path_first(declared_process: Payload, problems: tuple[str, ...]) -> None:
    """
    Arrange: a unit of a Python file of the codebase etl.
    Act: submit the declaration of a process.
    Assert: a process of the codebase must start with the parts of the file's path; a database routine need not.
    """
    result = accept_extraction(
        by_position([declared_process]),
        python_job(),
        Grounding(
            declared={"codebase:etl", "system:dw"},
            required_rules={},
            rules_in_scope={},
            held_scopes=(),
            glossaries=no_glossaries(),
            repo_system=None,
            standing=Standing(in_force=frozenset(), out_of_force={}, out_of_force_ids={}),
            codebases_of_others=frozenset(),
            transcript=None,
            rendering=False,
        ),
        Agent(kind="agent", name="extractor", model="small"),
        datetime(2026, 12, 1, tzinfo=UTC),
    )

    assert problems_of(result) == problems


@pytest.mark.parametrize(
    ("repo_system", "stored", "notes"),
    [
        pytest.param(
            SystemRef.model_validate({"kind": "system", "system": "dw"}),
            "process:system:dw/Integration/GenerateDateDimensionColumns",
            (
                "note: process:codebase:dw/Functions/GenerateDateDimensionColumns.sql/Integration."
                "GenerateDateDimensionColumns is a routine that the SQL file creates in a database, so it was stored "
                "as process:system:dw/Integration/GenerateDateDimensionColumns.",
            ),
            id="a repo with a system",
        ),
        pytest.param(
            None,
            "process:codebase:dw/Functions/GenerateDateDimensionColumns.sql/Integration.GenerateDateDimensionColumns",
            (),
            id="a repo without a system",
        ),
    ],
)
def test_a_routine_that_a_sql_file_creates_is_stored_in_the_system_of_its_repo(
    repo_system: SystemRef | None, stored: str, notes: tuple[str, ...]
) -> None:
    """
    Arrange: a unit of a SQL file of the codebase dw that creates a function, and the system of the repo or none.
    Act: submit the declaration of the function below the file's path, with the codebase as home.
    Assert: nothing is refused; with a system, the claim has the system as home and the qualified name split at the
    dots as path, and a note gives the key; without one, the claim is as written.
    """
    unit = SourceUnit(
        document="codebase:dw/Functions/GenerateDateDimensionColumns.sql",
        revision="9a1b2c3",
        first_line=1,
        lines=("def load_customers():",),
    )
    declared = process_declared(
        {"kind": "codebase", "codebase": "dw"},
        "Functions",
        "GenerateDateDimensionColumns.sql",
        "Integration.GenerateDateDimensionColumns",
    )

    result = accept_extraction(
        by_position([declared]),
        unit,
        Grounding(
            declared={"codebase:dw", "system:dw"},
            required_rules={},
            rules_in_scope={},
            held_scopes=(),
            glossaries=no_glossaries(),
            repo_system=repo_system,
            standing=Standing(in_force=frozenset(), out_of_force={}, out_of_force_ids={}),
            codebases_of_others=frozenset(),
            transcript=None,
            rendering=False,
        ),
        Agent(kind="agent", name="extractor", model="small"),
        datetime(2026, 12, 1, tzinfo=UTC),
    )

    assert problems_of(result) == ()
    assert [
        key_of(claim.statement.ref) for claim in result.claims if isinstance(claim.statement, ProcessDeclaration)
    ] == [stored]
    assert result.notes == notes


def rule_declared(name: str, expression: str) -> Payload:
    return {
        "statement": {
            "kind": "rule",
            "ref": {"kind": "rule", "rule": name},
            "description": "Deleted rows stay in the table.",
            "expression": expression,
        },
        "first_line": 5,
        "last_line": 5,
        "quote": "where deleted_at is null",
    }


def new_rule_scope(name: str) -> Payload:
    return {
        "statement": rule_scope(name, dataset("dw", "sales", "customers"), "holds"),
        "first_line": 5,
        "last_line": 5,
        "quote": "where deleted_at is null",
    }


@pytest.mark.parametrize(
    ("expression", "problems"),
    [
        pytest.param(
            "Deleted_At  IS NULL",
            (
                "findings.0: rule:not-deleted has the expression of rule:exclude-deleted, which is in scope on "
                "dataset:dw/sales/customers: use rule:exclude-deleted instead of declaring a new rule",
                "findings.1: rule:not-deleted is declared only by the refused findings.0",
            ),
            id="same expression in other case and spacing",
        ),
        pytest.param("deleted_at is not null", (), id="another expression"),
    ],
)
def test_new_rule_with_the_expression_of_a_rule_in_force_is_refused(expression: str, problems: tuple[str, ...]) -> None:
    """
    Arrange: a table on which the rule exclude-deleted is in force.
    Act: submit a new rule and its scope on that table.
    Assert: a new rule with the same expression is refused with the name of the existing rule, and its scope with
    it; another is accepted.
    """
    grounding = Grounding(
        declared=declared(),
        required_rules={},
        rules_in_scope={"dataset:dw/sales/customers": (RuleExpression("rule:exclude-deleted", "deleted_at is null"),)},
        held_scopes=(),
        glossaries=no_glossaries(),
        repo_system=None,
        standing=Standing(in_force=frozenset(), out_of_force={}, out_of_force_ids={}),
        codebases_of_others=frozenset(),
        transcript=None,
        rendering=False,
    )

    result = submit(return_of(rule_declared("not-deleted", expression), new_rule_scope("not-deleted")), grounding)

    assert problems_of(result) == problems


def glossary_grounding() -> Grounding:
    """An atlas with the concept customer in the default glossary, whose category party holds the category buyer."""
    return Grounding(
        declared={*declared(), "glossary:shop-0000", "category:shop-0000/party", "category:shop-0000/buyer"},
        required_rules={},
        rules_in_scope={},
        held_scopes=(),
        glossaries=GlossaryGrounding(
            parents={"category:shop-0000/buyer": frozenset({"category:shop-0000/party"})},
            stated_glossaries={},
            home_glossaries={"concept:customer": frozenset({"glossary:shop-0000"})},
            default_glossary="glossary:shop-0000",
        ),
        repo_system=None,
        standing=Standing(in_force=frozenset(), out_of_force={}, out_of_force_ids={}),
        codebases_of_others=frozenset(),
        transcript=None,
        rendering=False,
    )


def on_line_one(statement: Payload) -> Payload:
    return {"statement": statement, "first_line": 1, "last_line": 1, "quote": "insert into sales.customers"}


def test_an_agent_states_categories_term_fields_and_each_relation_kind() -> None:
    """
    Arrange: an atlas with a concept in the default glossary and a category of that glossary.
    Act: submit a new category, the concept in a category, an abbreviation, a usage and one relation of each kind.
    Assert: each finding becomes a claim.
    """
    findings = [
        on_line_one({"kind": "category", "ref": category("shop-0000", "client"), "name": "Client"}),
        on_line_one(
            {"kind": "concept_category", "concept": concept("customer"), "category": category("shop-0000", "party")}
        ),
        on_line_one({"kind": "abbreviation", "concept": concept("customer"), "text": "CUST"}),
        on_line_one({"kind": "usage", "concept": concept("customer"), "text": "Count once."}),
        *(
            on_line_one(
                {
                    "kind": "concept_relation",
                    "subject": concept("customer"),
                    "relation": kind,
                    "other": concept("party"),
                }
            )
            for kind in (
                "related_to",
                "synonym",
                "antonym",
                "preferred_term",
                "replacement",
                "translation",
                "narrower_than",
                "valid_value",
                "attribute_of",
                "same_as",
            )
        ),
    ]
    grounding = glossary_grounding()

    result = submit(findings, replace(grounding, declared={*grounding.declared, "concept:party"}))

    assert result.problems == ()
    assert len(result.claims) == len(findings)


def test_a_finding_whose_category_chain_returns_to_itself_or_whose_term_is_in_another_glossary_is_refused() -> None:
    """
    Arrange: an atlas where party holds buyer, and the concept customer in the default glossary.
    Act: submit party with buyer as parent, and customer in a category of another glossary.
    Assert: each finding is refused with its problem.
    """
    findings = [
        on_line_one(
            {
                "kind": "category",
                "ref": category("shop-0000", "party"),
                "name": "Party",
                "parent": category("shop-0000", "buyer"),
            }
        ),
        on_line_one({"kind": "concept_category", "concept": concept("customer"), "category": category("sales", "x")}),
    ]
    grounding = glossary_grounding()

    result = submit(findings, replace(grounding, declared={*grounding.declared, "glossary:sales", "category:sales/x"}))

    assert result.problems == (
        "findings.0: the parent chain of category:shop-0000/party through category:shop-0000/buyer returns to "
        "category:shop-0000/party: a category cannot hold itself",
        "findings.1: category:sales/x is in glossary:sales, and concept:customer is in glossary:shop-0000: use a "
        "category of the concept's own glossary",
    )
    assert result.claims == ()


def spoken_grounding(transcript: Transcript | None) -> Grounding:
    """The things of `declared`, no rule, and the stored text of the unit's revision when it is a transcript."""
    return Grounding(
        declared=declared(),
        required_rules={},
        rules_in_scope={},
        held_scopes=(),
        glossaries=no_glossaries(),
        repo_system=None,
        standing=Standing(in_force=frozenset(), out_of_force={}, out_of_force_ids={}),
        codebases_of_others=frozenset(),
        transcript=transcript,
        rendering=False,
    )


def spoken_finding(speaker: str) -> Payload:
    """A derivation of the region, quoted from line 3, with a speaker label."""
    return {**region_finding(), "speaker": speaker}


def test_a_speaker_whose_label_is_not_in_the_text_up_to_the_last_cited_line_is_refused() -> None:
    """
    Arrange: the stored text of a transcript whose label Bob first occurs after the cited line, and Ann's before it.
    Act: submit the finding with the speaker Bob, then with the speaker ann in other case and spacing.
    Assert: Bob is refused with the label and the line; ann is accepted with her label as written.
    """
    lines = (
        "Ann:   we load the customers",
        *load_script().lines[1:3],
        "Bob: and from crm",
    )
    grounding = spoken_grounding(Transcript(lines))

    by_bob = submit([spoken_finding("Bob")], grounding)
    by_ann = submit([spoken_finding(" ANN ")], grounding)

    assert problems_of(by_bob) == (
        "findings.0: the speaker 'Bob' is not in the text at or before line 3: give the label as the transcript "
        "writes it, or leave speaker out when the text does not show who speaks",
    )
    assert (problems_of(by_ann), by_ann.speakers) == ((), ("ANN",))


def test_a_speaker_of_a_passage_of_a_document_that_is_not_a_transcript_is_refused() -> None:
    """
    Arrange: a unit of a SQL file, which is no transcript.
    Act: submit a finding with a speaker.
    Assert: it is refused, because only a transcript passage has a speaker.
    """
    result = submit([spoken_finding("Ann")], spoken_grounding(None))

    assert result.claims == ()
    assert problems_of(result) == (
        "findings.0: the speaker 'Ann' says a passage of a transcript, and this document is not a transcript: "
        "leave speaker out",
    )
