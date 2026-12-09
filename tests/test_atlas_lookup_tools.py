import asyncio
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.client.client import CallToolResult
from fastmcp.exceptions import ToolError
from mcp.types import TextContent

from agent_skills_mcp.atlas.claims import (
    Agent,
    Claim,
    Method,
    Passage,
    Person,
    Reading,
    Reason,
    Rejected,
    Report,
    Script,
    Upheld,
)
from agent_skills_mcp.atlas.index import add_records
from agent_skills_mcp.server import build_server
from agent_skills_mcp.settings import AtlasSettings, ServerSettings
from tests.atlas_db import Atlases, add_cited_revisions, build_test_project, fill
from tests.atlas_payloads import Payload, concept, dataset, field, parse, process, rule, system
from tests.atlas_units import read_by_extractor

type ToolCaller = Callable[[str, Mapping[str, object]], str]


def recorded() -> datetime:
    return datetime(2026, 12, 1, tzinfo=UTC)


def reported(payload: Payload) -> Claim:
    return Claim.record(
        parse(payload),
        Report(kind="report", origin="the data team", content="stated in a meeting"),
        Script(kind="script", name="test"),
        recorded(),
    )


def revision() -> str:
    """A revision as the atlas computes one: the start of a hash of the document's text."""
    return "3f2a9c41d07be5a8"


def read_in_code(payload: Payload, document: str, line: int, quote: str) -> Claim:
    return Claim.record(
        parse(payload),
        Passage(kind="passage", document=document, revision=revision(), first_line=line, last_line=line, quote=quote),
        Agent(kind="agent", name="reader", model="small"),
        recorded(),
    )


def verifier() -> Agent:
    return Agent(kind="agent", name="verifier", model="top")


def load_job() -> Payload:
    return process(system("dw"), "jobs", "load_customers")


def mart_job() -> Payload:
    return process(system("bi"), "jobs", "build_mart")


def mart_job_named_by_its_file() -> Payload:
    """The mart job under a second key, as a second extracting agent named it."""
    return process(system("bi"), "build_mart")


def scoring_job() -> Payload:
    return process(system("dw"), "jobs", "score_customers")


def declarations() -> list[Claim]:
    datasets = [
        dataset("crm", "public", "customer"),
        dataset("erp", "main", "clients"),
        dataset("dw", "staging", "customer_raw"),
        dataset("dw", "sales", "customers"),
        dataset("bi", "marts", "customer_regions"),
    ]
    fields = [
        field("crm", "public", "customer", "id"),
        field("crm", "public", "customer", "postal_code"),
        field("crm", "public", "customer", "deleted_at"),
        field("erp", "main", "clients", "client_no"),
        field("dw", "staging", "customer_raw", "id"),
        field("dw", "sales", "customers", "customer_key"),
        field("dw", "sales", "customers", "region"),
        field("dw", "sales", "customers", "lifetime_value"),
        field("bi", "marts", "customer_regions", "customer_key"),
        field("bi", "marts", "customer_regions", "region_code"),
        field("bi", "marts", "customer_regions", "value_band"),
    ]
    return [
        *(reported({"kind": "system", "ref": system(name)}) for name in ("crm", "erp", "dw", "bi")),
        *(reported({"kind": "dataset", "ref": ref}) for ref in datasets),
        *(reported({"kind": "field", "ref": ref, "data_type": "text"}) for ref in fields),
        reported({"kind": "process", "ref": load_job()}),
        reported({"kind": "process", "ref": mart_job()}),
        reported({"kind": "process", "ref": mart_job_named_by_its_file()}),
        reported({"kind": "process", "ref": scoring_job()}),
        reported({"kind": "concept", "ref": concept("customer"), "definition": "A party that buys from the company."}),
        reported(
            {
                "kind": "rule",
                "ref": rule("exclude-deleted-records"),
                "description": "A deleted customer stays in the table with the time of its deletion.",
                "expression": "deleted_at is null",
            }
        ),
    ]


def derivation(target: Payload, source: Payload, transformation: str, **details: object) -> Payload:
    return {"kind": "derivation", "target": target, "source": source, "transformation": transformation, **details}


def rejected_input() -> Claim:
    return reported(
        derivation(
            field("dw", "sales", "customers", "region"), field("erp", "main", "clients", "client_no"), "transformation"
        )
    )


def load_writes_customers() -> Claim:
    return read_in_code(
        {"kind": "access", "process": load_job(), "asset": dataset("dw", "sales", "customers"), "mode": "write"},
        "dw:jobs/load_customers.sql",
        1,
        "insert into sales.customers",
    )


def company_claims() -> list[Claim]:
    """
    A customer system with soft-deleted rows, a second upstream system, a warehouse and a reporting system.

    A warehouse job loads a table from the customer system and removes the deleted rows. A raw copy keeps them.
    A mart job in the reporting system copies and renames warehouse columns and computes a band from a value
    that the warehouse builds at run time.
    """
    load = "dw:jobs/load_customers.sql"
    return [
        *declarations(),
        reported(
            {
                "kind": "description",
                "subject": field("dw", "sales", "customers", "region"),
                "text": "Two-letter sales area.",
            }
        ),
        reported(
            {
                "kind": "rule_scope",
                "rule": rule("exclude-deleted-records"),
                "scope": dataset("crm", "public", "customer"),
                "status": "required",
            }
        ),
        read_in_code(
            {
                "kind": "rule_scope",
                "rule": rule("exclude-deleted-records"),
                "scope": dataset("dw", "sales", "customers"),
                "status": "holds",
            },
            load,
            14,
            "where deleted_at is null",
        ),
        load_writes_customers(),
        read_in_code(
            derivation(
                dataset("dw", "sales", "customers"),
                field("crm", "public", "customer", "deleted_at"),
                "filter",
                process=load_job(),
                expression="deleted_at is null",
            ),
            load,
            14,
            "where deleted_at is null",
        ),
        read_in_code(
            derivation(
                field("dw", "sales", "customers", "customer_key"),
                field("crm", "public", "customer", "id"),
                "identity",
                process=load_job(),
            ),
            load,
            11,
            "id as customer_key",
        ),
        read_in_code(
            derivation(
                field("dw", "sales", "customers", "region"),
                field("crm", "public", "customer", "postal_code"),
                "transformation",
                process=load_job(),
                expression="substr(postal_code, 1, 2)",
            ),
            load,
            12,
            "substr(postal_code, 1, 2) as region",
        ),
        rejected_input(),
        reported(
            {
                "kind": "gap",
                "subject": field("dw", "sales", "customers", "lifetime_value"),
                "missing": "derivation",
                "cause": "decided_at_run_time",
            }
        ),
        reported(
            derivation(
                field("dw", "staging", "customer_raw", "id"), field("crm", "public", "customer", "id"), "identity"
            )
        ),
        reported(
            derivation(
                field("bi", "marts", "customer_regions", "customer_key"),
                field("dw", "sales", "customers", "customer_key"),
                "identity",
                process=mart_job(),
            )
        ),
        *(
            read_in_code(
                derivation(
                    field("bi", "marts", "customer_regions", "region_code"),
                    field("dw", "sales", "customers", "region"),
                    "identity",
                    process=job,
                ),
                "bi:jobs/build_mart.sql",
                4,
                "region as region_code",
            )
            for job in (mart_job(), mart_job_named_by_its_file())
        ),
        read_in_code(
            {
                "kind": "access",
                "process": scoring_job(),
                "asset": field("dw", "sales", "customers", "lifetime_value"),
                "mode": "write",
            },
            "dw:jobs/score_customers.py",
            20,
            "update sales.customers set lifetime_value = %s",
        ),
        read_in_code(
            {"kind": "gap", "subject": scoring_job(), "missing": "derivation", "cause": "decided_at_run_time"},
            "dw:jobs/score_customers.py",
            18,
            "query = build_query(config)",
        ),
        reported(
            derivation(
                field("bi", "marts", "customer_regions", "value_band"),
                field("dw", "sales", "customers", "lifetime_value"),
                "transformation",
                process=mart_job(),
                expression="ntile(4) over (order by lifetime_value)",
            )
        ),
        reported(
            {
                "kind": "access",
                "process": mart_job(),
                "asset": dataset("bi", "marts", "customer_regions"),
                "mode": "write",
            }
        ),
        reported(
            {
                "kind": "meaning",
                "asset": field("crm", "public", "customer", "id"),
                "concept": concept("customer"),
                "match": "exact",
            }
        ),
        reported(
            {
                "kind": "meaning",
                "asset": field("erp", "main", "clients", "client_no"),
                "concept": concept("customer"),
                "match": "exact",
            }
        ),
    ]


@pytest.fixture
def atlas(data_dir: Path) -> Path:
    root = data_dir
    fill(root, claims=company_claims())
    fill(
        root,
        verdicts=[
            Rejected(
                outcome="rejected",
                claim=rejected_input().id,
                producer=verifier(),
                recorded=recorded(),
                reason=Reason.wrong_thing,
            ),
            Upheld(
                outcome="upheld",
                claim=load_writes_customers().id,
                producer=verifier(),
                recorded=recorded(),
                method=Method.stated,
            ),
        ],
    )
    return root


def lines_with(text: str, part: str) -> list[str]:
    return [line for line in text.splitlines() if part in line]


def steps(text: str) -> list[tuple[str, str]]:
    """Each line `step N: fact | claims` as the step and the fact."""
    parsed: list[tuple[str, str]] = []
    for line in text.splitlines():
        step, _, rest = line.partition(": ")
        if step.startswith("step "):
            parsed.append((step, rest.split(" | ", 1)[0]))
    return parsed


def claims_of(line: str) -> list[str]:
    """The claims of a line `fact | claim; claim`."""
    return line.split(" | ", 1)[1].split("; ")


def test_derived_column_is_traced_across_two_steps_and_two_systems(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: a reporting column copied under a new name from a warehouse column, which a job computes from an
    upstream column of another system while it filters the upstream table.
    Act: trace the reporting column upstream.
    Assert: the first step reaches the warehouse column, and the second steps reach the upstream column and the
    upstream field that filters the warehouse table.
    """
    text = call_tool("atlas_upstream", {"key": "field:bi/marts/customer_regions/region_code"})

    assert sorted(steps(text)) == [
        ("step 1", "field:bi/marts/customer_regions/region_code <- field:dw/sales/customers/region (identity)"),
        ("step 2", "dataset:dw/sales/customers <- field:crm/public/customer/deleted_at (filter)"),
        ("step 2", "field:dw/sales/customers/region <- field:crm/public/customer/postal_code (transformation)"),
    ]


def test_rename_stated_under_two_process_keys_is_one_line_with_one_revision(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: a reporting column copied under a new name, stated by two claims on the same lines that name the job
    by two different keys.
    Act: trace the reporting column upstream.
    Assert: the rename is one line with both claims, each with its process, and the revision of the cited document
    is given at its first citation only.
    """
    text = call_tool("atlas_upstream", {"key": "field:bi/marts/customer_regions/region_code"})

    (rename,) = lines_with(text, "<- field:dw/sales/customers/region (identity)")
    assert [claim.split(", ", 1)[1] for claim in claims_of(rename)] == [
        f'by process:system:bi/jobs/build_mart, bi:jobs/build_mart.sql@{revision()}#L4-L4 (code) "region as region_code"',
        'by process:system:bi/build_mart, bi:jobs/build_mart.sql#L4-L4 (code) "region as region_code"',
    ]
    assert text.count(f"dw:jobs/load_customers.sql@{revision()}") == 1


def test_column_computed_from_part_of_another_shows_its_expression_and_citation(
    call_tool: ToolCaller, atlas: Path
) -> None:
    """
    Arrange: a warehouse column computed from part of an upstream column, and a rejected claim of a second input.
    Act: trace the column upstream.
    Assert: the input line shows the transformation, the expression, its state and the cited lines, the revision of
    the cited document is given once, and the rejected input is absent.
    """
    text = call_tool("atlas_upstream", {"key": "field:dw/sales/customers/region"})

    (computed,) = lines_with(text, "<- field:crm/public/customer/postal_code (transformation) | ")
    (claim,) = claims_of(computed)
    assert claim.split(" ", 1)[1] == (
        "unverified by agent reader, by process:system:dw/jobs/load_customers [substr(postal_code, 1, 2)], "
        'dw:jobs/load_customers.sql#L12-L12 (code) "substr(postal_code, 1, 2) as region"'
    )
    assert text.count(f"dw:jobs/load_customers.sql@{revision()}#L") == 1
    assert "erp" not in text


def test_process_that_populates_a_table_is_among_the_claims_about_it(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: a job that writes a table, with a verdict that upholds the claim.
    Act: ask about the table.
    Assert: one line names the job as writer, with the upheld state, the cited line with the kind of its source and
    its quote, and the verdict that upheld it.
    """
    text = call_tool("atlas_about", {"key": "dataset:dw/sales/customers"})

    (writes,) = lines_with(text, "writes dataset:dw/sales/customers")
    assert writes.startswith("process:system:dw/jobs/load_customers writes dataset:dw/sales/customers | ")
    assert claims_of(writes) == [
        f'{load_writes_customers().id} upheld, dw:jobs/load_customers.sql#L1-L1 (code) "insert into sales.customers", '
        "upheld by agent verifier (stated)"
    ]
    assert text.count(f"dw:jobs/load_customers.sql@{revision()}#L") == 1


def test_renamed_copies_are_found_downstream_step_by_step(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: an upstream key column that a raw table copies, a warehouse table copies under a new name, and a
    reporting table copies from the warehouse.
    Act: trace the upstream column downstream.
    Assert: both copies of the first step start at the upstream column, and the second step starts at the renamed
    warehouse column.
    """
    text = call_tool("atlas_downstream", {"key": "field:crm/public/customer/id"})

    assert sorted(steps(text)) == [
        ("step 1", "field:dw/sales/customers/customer_key <- field:crm/public/customer/id (identity)"),
        ("step 1", "field:dw/staging/customer_raw/id <- field:crm/public/customer/id (identity)"),
        ("step 2", "field:bi/marts/customer_regions/customer_key <- field:dw/sales/customers/customer_key (identity)"),
    ]


def test_columns_with_one_meaning_under_different_names_are_found_by_the_concept(
    call_tool: ToolCaller, atlas: Path
) -> None:
    """
    Arrange: two columns with different names in two systems that both identify a customer.
    Act: ask about the concept.
    Assert: each column has one line that says it stores the concept, with state and citation.
    """
    text = call_tool("atlas_about", {"key": "concept:customer"})

    assert [
        (line.split(" | ", 1)[0], [claim.split(", ", 1)[1] for claim in claims_of(line)])
        for line in lines_with(text, " stores concept:customer")
    ] == [
        (
            "field:crm/public/customer/id stores concept:customer (exact)",
            ['reported by the data team: "stated in a meeting"'],
        ),
        (
            "field:erp/main/clients/client_no stores concept:customer (exact)",
            ['reported by the data team: "stated in a meeting"'],
        ),
    ]


@pytest.mark.parametrize(
    ("key", "status", "decided_by"),
    [
        pytest.param(
            "dataset:crm/public/customer",
            "required",
            "required on dataset:crm/public/customer",
            id="the table where it is required",
        ),
        pytest.param(
            "field:dw/staging/customer_raw/id",
            "required",
            "required on dataset:crm/public/customer",
            id="a raw copy in another system",
        ),
        pytest.param(
            "field:bi/marts/customer_regions/customer_key",
            "holds",
            "holds on dataset:dw/sales/customers",
            id="a copy of the table whose load applies it",
        ),
    ],
)
def test_soft_delete_rule_reaches_downstream_tables(
    call_tool: ToolCaller, atlas: Path, key: str, status: str, decided_by: str
) -> None:
    """
    Arrange: a soft-delete rule required on an upstream table, a raw copy, and a loaded table where it holds.
    Act: ask for the rules of a thing.
    Assert: the rule has its status, its expression on the declaration line, and the claim of the deciding scope.
    """
    text = call_tool("atlas_rules", {"key": key})

    lines = text.splitlines()
    assert lines[0] == f"rule:exclude-deleted-records {status}"
    assert lines[1].split(" | ")[0].endswith("[deleted_at is null]")
    assert [claim.split(", ", 1)[1] for claim in claims_of(lines[1])] == [
        'reported by the data team: "stated in a meeting"'
    ]
    assert len(lines) == 3
    assert lines[2].startswith(f"  decided by rule:exclude-deleted-records {decided_by} | c-")


def test_trace_that_stops_at_a_gap_shows_the_gap(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: a reporting column computed from a warehouse column whose inputs are decided at run time.
    Act: trace the reporting column upstream.
    Assert: the step to the warehouse column is followed by the gap on it.
    """
    text = call_tool("atlas_upstream", {"key": "field:bi/marts/customer_regions/value_band"})

    lines = text.splitlines()
    assert lines[0].startswith("step 1: ")
    assert "<- field:dw/sales/customers/lifetime_value (transformation)" in lines[0]
    assert (
        "field:dw/sales/customers/lifetime_value has no known derivation (decided_at_run_time)"
        in lines_with(text, "gap: ")[0]
    )


def test_trace_that_ends_at_a_process_with_a_gap_shows_the_gap(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: a reporting column computed from a warehouse column that a job writes, and a gap on the job that says
    its query is built at run time.
    Act: trace the reporting column upstream.
    Assert: the gap on the job is listed with its cited line.
    """
    text = call_tool("atlas_upstream", {"key": "field:bi/marts/customer_regions/value_band"})

    (gap,) = lines_with(text, "gap: process:")
    assert gap.startswith(
        "gap: process:system:dw/jobs/score_customers has no known derivation (decided_at_run_time) | "
    )
    assert gap.endswith(f'dw:jobs/score_customers.py@{revision()}#L18-L18 (code) "query = build_query(config)"')


def test_about_a_process_shows_its_gap(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: a job whose query is built at run time, with a gap and a write access.
    Act: ask about the job.
    Assert: one line states the gap, and one line the access.
    """
    text = call_tool("atlas_about", {"key": "process:system:dw/jobs/score_customers"})

    assert [line.split(" | ")[0] for line in text.splitlines() if line.startswith("process:")] == [
        "process:system:dw/jobs/score_customers writes field:dw/sales/customers/lifetime_value",
        "process:system:dw/jobs/score_customers has no known derivation (decided_at_run_time)",
    ]


def test_find_gives_one_key_per_line(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: a warehouse column and a reporting column whose names hold one word, and no search by meaning.
    Act: find things by the word.
    Assert: both keys are listed, one per line with the reason, then a line that says search by meaning was not
    available.
    """
    text = call_tool("atlas_find", {"text": "REGION"})

    assert text.splitlines()[:-1] == [
        "dataset:bi/marts/customer_regions | name",
        "field:bi/marts/customer_regions/region_code | name",
        "field:dw/sales/customers/region | name",
    ]
    assert text.splitlines()[-1].startswith("Search by meaning was not available")


@pytest.mark.parametrize("tool", ["atlas_about", "atlas_upstream", "atlas_downstream", "atlas_rules", "atlas_concept"])
def test_unknown_key_names_the_find_tool(call_tool: ToolCaller, atlas: Path, tool: str) -> None:
    """
    Arrange: an atlas without the key.
    Act: call a tool that takes a key.
    Assert: the error says to call the find tool.
    """
    with pytest.raises(ToolError, match="Call atlas_find"):
        call_tool(tool, {"key": "field:crm/public/customer/mail"})


def test_atlas_without_records_is_refused(call_tool: ToolCaller, tmp_path: Path) -> None:
    """
    Arrange: an empty directory.
    Act: read its schema.
    Assert: the error says that the atlas has no claims.
    """
    with pytest.raises(ToolError, match="has no claims"):
        call_tool("atlas_schema", {})


@pytest.mark.parametrize(
    ("sql", "parameters"),
    [
        pytest.param("select nothing from nowhere", {}, id="no table"),
        pytest.param("delete from claim where id = :id", {"id": "c1"}, id="write"),
        pytest.param("select count(*) from task", {}, id="ledger table"),
        pytest.param("attach :path as e", {"path": "/nonexistent/atlas.db"}, id="attach"),
        pytest.param("pragma query_only = off", {}, id="pragma"),
        pytest.param("select 1; select 2", {}, id="two statements"),
        pytest.param("select length(zeroblob(20000000))", {}, id="value past the length limit"),
    ],
)
def test_sql_that_the_index_refuses_says_what_to_do(
    call_tool: ToolCaller, atlas: Path, sql: str, parameters: dict[str, str]
) -> None:
    """
    Arrange: an atlas.
    Act: query it with SQL that names no table, that writes, that reads the task ledger, that attaches a file,
    that sets a pragma, that holds two statements, or that builds a value longer than the length limit.
    Assert: the error says to read the schema.
    """
    with pytest.raises(ToolError, match="Call atlas_schema"):
        call_tool("atlas_query", {"sql": sql, "parameters": parameters})


@pytest.mark.parametrize(
    ("sql", "parameters", "problems"),
    [
        pytest.param(
            "select kind from thing where key = 'dataset:dw/sales/customers'",
            {},
            ["The statement holds a single quote. It holds no quoted text, not even in a comment."],
            id="key literal",
        ),
        pytest.param(
            "select key from thing where kind = :kind",
            {"key": "dataset:dw/x"},
            [
                "The statement names :kind, and parameters holds no value for it.",
                "parameters holds 'key', which the statement does not name as :key. Remove it, or name it.",
            ],
            id="name without a value and an unused value",
        ),
    ],
)
def test_query_with_a_value_outside_parameters_says_how_to_pass_it(
    call_tool: ToolCaller, atlas: Path, sql: str, parameters: dict[str, str], problems: list[str]
) -> None:
    """
    Arrange: an atlas.
    Act: query it with a key as a quoted literal, or with a name without a value and a value the statement does not
    name.
    Assert: the error names each problem and shows a key passed as a parameter.
    """
    with pytest.raises(ToolError) as raised:
        call_tool("atlas_query", {"sql": sql, "parameters": parameters})

    assert str(raised.value).splitlines() == [
        *problems,
        "Put each value in parameters and name it in the statement as :name, as in "
        '`select kind from thing where key = :key` with parameters {"key": "dataset:shop/crm/customer"}.',
    ]


def test_query_reads_a_parameter_as_plain_data(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: an atlas.
    Act: select the things whose key equals a value with a quote and a second statement, then count the claims.
    Assert: the first query matches nothing, and the claims are all still there.
    """
    before = call_tool("atlas_query", {"sql": "select count(*) from claim"})

    matched = call_tool(
        "atlas_query",
        {"sql": "select key from thing where key = :key", "parameters": {"key": "x'; delete from claim; --"}},
    )

    assert matched.splitlines() == ["key"]
    assert call_tool("atlas_query", {"sql": "select count(*) from claim"}) == before


def test_query_answers_with_a_header_and_one_line_per_row(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: three jobs that each write a table or a column.
    Act: select the writers with the state of each claim.
    Assert: a header line, then one line per writer.
    """
    sql = """
        select access.process, access.asset, claim.state
        from access join claim on claim.id = access.claim
        where access.mode = :mode order by access.process
    """

    text = call_tool("atlas_query", {"sql": sql, "parameters": {"mode": "write"}})

    assert text.splitlines() == [
        "process | asset | state",
        "process:system:bi/jobs/build_mart | dataset:bi/marts/customer_regions | unverified",
        "process:system:dw/jobs/load_customers | dataset:dw/sales/customers | upheld",
        "process:system:dw/jobs/score_customers | field:dw/sales/customers/lifetime_value | unverified",
    ]


def test_query_result_is_cut_and_says_how_to_narrow(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: an atlas.
    Act: select a thousand generated rows.
    Assert: the result holds a header and 50 rows, then says that it was cut and how to narrow the query.
    """
    sql = "with recursive n (x) as (select 1 union all select x + 1 from n where x < 1000) select x from n"

    lines = call_tool("atlas_query", {"sql": sql}).splitlines()

    assert lines[:2] == ["x", "1"]
    assert lines[50] == "50"
    assert lines[51:] == ["(only the first 50 rows)", "Narrow the query with a where clause, a limit or an aggregate."]


def test_schema_lists_the_tables_and_columns(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: an atlas.
    Act: read the schema.
    Assert: the derivation table is listed with its columns, the next line gives the table's comment, and a line
    after it explains the column direct.
    """
    text = call_tool("atlas_schema", {})

    lines = text.splitlines()
    position = lines.index("derivation: id, claim, target, source, transformation, direct, process, expression")
    assert lines[position + 1] == "  The target gets data from the source."
    assert any(line.startswith("  direct: 1 where") for line in lines[position + 2 : position + 10])


def chain(length: int) -> list[Claim]:
    links = [field("dw", "work", "chain", f"f{number}") for number in range(length + 1)]
    return [
        reported({"kind": "system", "ref": system("dw")}),
        reported({"kind": "dataset", "ref": dataset("dw", "work", "chain")}),
        *(reported({"kind": "field", "ref": link}) for link in links),
        *(reported(derivation(target, source, "identity")) for source, target in pairwise(links)),
    ]


def test_long_trace_is_cut_and_says_where_to_continue(call_tool: ToolCaller, tmp_path: Path) -> None:
    """
    Arrange: a column at the end of a chain of 45 copies.
    Act: trace it upstream.
    Assert: the nearest 40 steps are shown in order, then a line says how to follow the trace further.
    """
    fill(tmp_path, claims=chain(45))

    lines = call_tool("atlas_upstream", {"key": "field:dw/work/chain/f45"}).splitlines()

    assert [line.split(":")[0] for line in lines[:40]] == [f"step {hop}" for hop in range(1, 41)]
    assert lines[40:] == [
        "(5 more lines cut. Call atlas_upstream with a thing from the last step shown to follow the trace further.)"
    ]


def test_trace_bound_follows_the_settings(data_dir: Path, tmp_path: Path) -> None:
    """
    Arrange: a column at the end of a chain of 5 copies, and a server whose traces list at most 3 steps.
    Act: trace the column upstream.
    Assert: the nearest 3 steps are shown, then a line says how many were cut.
    """
    fill(tmp_path, claims=chain(5))
    settings = ServerSettings(
        data_dir=data_dir, vexicon_requirement="vexicon[mcp]==0.0.0", atlas=AtlasSettings(listed_steps=3)
    )

    async def trace() -> CallToolResult:
        async with Client(build_server(settings)) as client:
            return await client.call_tool("atlas_upstream", {"key": "field:dw/work/chain/f5"})

    match asyncio.run(trace()).content:
        case [TextContent(text=text)]:
            lines = text.splitlines()
        case other:
            pytest.fail(f"expected one text, got {other}")

    assert [line.split(":")[0] for line in lines[:3]] == ["step 1", "step 2", "step 3"]
    assert lines[3].startswith("(2 more lines cut.")


def test_find_matches_a_description(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: a column whose description holds words that no name holds.
    Act: find things by those words.
    Assert: the column is found.
    """
    text = call_tool("atlas_find", {"text": "sales AREA"})

    assert text.splitlines()[:-1] == ["field:dw/sales/customers/region | Two-letter sales area."]


@pytest.mark.parametrize(
    ("key", "contained"),
    [
        pytest.param(
            "dataset:crm/public/customer",
            [
                "  field:crm/public/customer/deleted_at type text",
                "  field:crm/public/customer/id type text",
                "  field:crm/public/customer/postal_code type text",
            ],
            id="the fields of a dataset with their types",
        ),
        pytest.param(
            "system:dw",
            [
                "  dataset:dw/sales/customers",
                "  dataset:dw/staging/customer_raw",
                "  process:system:dw/jobs/load_customers",
                "  process:system:dw/jobs/score_customers",
            ],
            id="the datasets and processes of a system",
        ),
    ],
)
def test_about_lists_what_a_thing_contains(call_tool: ToolCaller, atlas: Path, key: str, contained: list[str]) -> None:
    """
    Arrange: a system with two tables and two jobs, and a table with three typed columns.
    Act: ask about the thing.
    Assert: after its claims, a `contains:` line and one line per contained thing, with the data type of each field.
    """
    text = call_tool("atlas_about", {"key": key})

    lines = text.splitlines()
    assert lines[-len(contained) - 1 :] == ["contains:", *contained]


def test_long_contents_are_cut_and_say_how_to_narrow(call_tool: ToolCaller, tmp_path: Path) -> None:
    """
    Arrange: a table with 205 columns.
    Act: ask about the table.
    Assert: 200 columns are listed, then a line says how to select the rest.
    """
    fill(tmp_path, claims=chain(204))

    lines = call_tool("atlas_about", {"key": "dataset:dw/work/chain"}).splitlines()

    assert len([line for line in lines if line.startswith("  field:")]) == 200
    assert lines[-1].startswith("(5 more lines cut. Select from the thing table with atlas_query where container")


def test_document_cited_at_two_revisions_keeps_the_revision_on_each_citation(
    call_tool: ToolCaller, tmp_path: Path
) -> None:
    """
    Arrange: a table and two descriptions of it from two revisions of one document, with no reading of either.
    Act: ask about the table.
    Assert: each description cites the document with its own revision.
    """
    table = dataset("dw", "sales", "customers")
    descriptions = [
        Claim.record(
            parse({"kind": "description", "subject": table, "text": text}),
            Passage(kind="passage", document="dw:README.md", revision=cited, first_line=1, last_line=1, quote=text),
            Agent(kind="agent", name="reader", model="small"),
            recorded(),
        )
        for cited, text in (("0000000000000001", "All customers."), ("0000000000000002", "Active customers."))
    ]
    fill(
        tmp_path,
        claims=[
            reported({"kind": "system", "ref": system("dw")}),
            reported({"kind": "dataset", "ref": table}),
            *descriptions,
        ],
    )

    text = call_tool("atlas_about", {"key": "dataset:dw/sales/customers"})

    assert [line.rsplit(", ", 1)[1] for line in lines_with(text, "customers.")] == [
        'dw:README.md@0000000000000001#L1-L1 (code) "All customers."',
        'dw:README.md@0000000000000002#L1-L1 (code) "Active customers."',
    ]


def test_query_that_runs_past_the_time_bound_says_how_to_narrow(data_dir: Path, atlas: Path) -> None:
    """
    Arrange: an atlas, and a server whose SQL statements may run a fifth of a second.
    Act: count the rows of a recursive common table expression that never ends.
    Assert: the error says that the SQL was stopped and how to narrow it.
    """
    settings = ServerSettings(
        data_dir=data_dir,
        vexicon_requirement="vexicon[mcp]==0.0.0",
        atlas=AtlasSettings(query_time=timedelta(milliseconds=200)),
    )
    sql = "with recursive c (x) as (select 1 union all select x + 1 from c) select count(*) from c"

    async def query() -> CallToolResult:
        async with Client(build_server(settings)) as client:
            return await client.call_tool("atlas_query", {"sql": sql}, raise_on_error=False)

    result = asyncio.run(query())

    assert result.is_error
    match result.content:
        case [TextContent(text=text)]:
            assert text.startswith("The SQL ran longer than 0.2 seconds and was stopped. Narrow the query")
        case other:
            pytest.fail(f"expected one text, got {other}")


def test_about_leaves_out_rejected_claims_and_counts_them(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: a warehouse column with a rejected claim of an input from a second system.
    Act: ask about the column.
    Assert: no line names the rejected input, and the last line counts the one claim left out.
    """
    text = call_tool("atlas_about", {"key": "field:dw/sales/customers/region"})

    assert "erp" not in text
    assert text.splitlines()[-1] == "(1 rejected claims left out)"


def test_lookup_answers_while_another_process_holds_the_write_lock(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: an atlas whose index holds every record, and a write transaction that a second registry holds open,
    as another server process does during a long build.
    Act: ask about a table through a new server.
    Assert: the answer arrives while the write transaction is still open.
    """
    call_tool("atlas_find", {"text": "customers"})

    with (
        ThreadPoolExecutor(max_workers=1) as pool,
        Atlases() as other,
        other.open(atlas).writer.begin(),
    ):
        answer = pool.submit(call_tool, "atlas_about", {"key": "dataset:dw/sales/customers"})
        text = answer.result(timeout=20)

    assert "writes dataset:dw/sales/customers" in text


def test_state_that_a_person_decided_names_the_person(call_tool: ToolCaller, atlas: Path) -> None:
    """
    Arrange: a job's write access that a verifier upheld and a person then rejected.
    Act: ask about the loaded table, then again after the person upheld the access.
    Assert: while the rejection decides, the access is left out and no line names a person. After the person
    upheld it, its line names the person.
    """
    person = Person(kind="person", name="jane-doe")
    fill(
        atlas,
        verdicts=[
            Rejected(
                outcome="rejected",
                claim=load_writes_customers().id,
                producer=person,
                recorded=recorded(),
                reason=Reason.not_stated,
            )
        ],
    )
    rejected = call_tool("atlas_about", {"key": "dataset:dw/sales/customers"})
    fill(
        atlas,
        verdicts=[
            Upheld(
                outcome="upheld",
                claim=load_writes_customers().id,
                producer=person,
                recorded=recorded() + timedelta(days=1),
                method=Method.stated,
            )
        ],
    )

    upheld = call_tool("atlas_about", {"key": "dataset:dw/sales/customers"})

    assert lines_with(rejected, "writes dataset:dw/sales/customers") == []
    assert "by person" not in rejected
    (writes,) = lines_with(upheld, "writes dataset:dw/sales/customers")
    assert claims_of(writes) == [
        f"{load_writes_customers().id} upheld by person jane-doe, "
        'dw:jobs/load_customers.sql#L1-L1 (code) "insert into sales.customers", upheld by agent verifier (stated), '
        "rejected by person jane-doe (not_stated), upheld by person jane-doe (stated)"
    ]


def two_source_atlas(root: Path) -> Path:
    """
    A warehouse table whose column region comes from the customer system and whose column client_no comes from a
    second system. A job filters the whole table by a column of the customer system.
    """
    fill(
        root,
        claims=[
            *declarations(),
            reported(
                derivation(
                    field("dw", "sales", "customers", "region"),
                    field("crm", "public", "customer", "postal_code"),
                    "transformation",
                )
            ),
            reported(
                derivation(
                    field("dw", "sales", "customers", "customer_key"),
                    field("erp", "main", "clients", "client_no"),
                    "identity",
                )
            ),
            reported(
                derivation(
                    dataset("dw", "sales", "customers"), field("crm", "public", "customer", "deleted_at"), "filter"
                )
            ),
        ],
    )
    return root


@pytest.mark.parametrize(
    ("tool", "key", "expected"),
    [
        pytest.param(
            "atlas_upstream",
            "field:dw/sales/customers/region",
            [
                ("step 1", "dataset:dw/sales/customers <- field:crm/public/customer/deleted_at (filter)"),
                ("step 1", "field:dw/sales/customers/region <- field:crm/public/customer/postal_code (transformation)"),
            ],
            id="upstream of one field",
        ),
        pytest.param(
            "atlas_downstream",
            "field:erp/main/clients/client_no",
            [("step 1", "field:dw/sales/customers/customer_key <- field:erp/main/clients/client_no (identity)")],
            id="downstream of one source",
        ),
    ],
)
def test_trace_of_a_field_leaves_out_the_other_fields_of_its_dataset(
    call_tool: ToolCaller, tmp_path: Path, tool: str, key: str, expected: list[tuple[str, str]]
) -> None:
    """
    Arrange: a table with two derived fields from different sources, and a filter of the whole table.
    Act: trace one field upstream, and one source downstream.
    Assert: the trace holds the derivations of that field and of the whole table, and not those of the other field.
    """
    two_source_atlas(tmp_path)

    text = call_tool(tool, {"key": key})

    assert sorted(steps(text)) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("customer regions", ["dataset:bi/marts/customer_regions"], id="a space for an underscore"),
        pytest.param("Region-Code", ["field:bi/marts/customer_regions/region_code"], id="a hyphen for an underscore"),
    ],
)
def test_find_counts_a_space_an_underscore_and_a_hyphen_as_one(
    call_tool: ToolCaller, atlas: Path, text: str, expected: list[str]
) -> None:
    """
    Arrange: a mart table and a column whose names join their words with underscores.
    Act: find them with the words joined by a space or a hyphen.
    Assert: each is found.
    """
    found = call_tool("atlas_find", {"text": text})

    assert [line.split(" | ")[0] for line in found.splitlines()[:-1]] == expected


def test_about_a_dataset_lists_the_relationships_of_its_fields(call_tool: ToolCaller, tmp_path: Path) -> None:
    """
    Arrange: a mart table whose column customer_key matches the column customer_key of a warehouse table.
    Act: ask about each table.
    Assert: both answers list the relationship, so that one call gives a join path.
    """
    root = tmp_path
    joined = reported(
        {
            "kind": "relationship",
            "left": [field("bi", "marts", "customer_regions", "customer_key")],
            "right": [field("dw", "sales", "customers", "customer_key")],
            "cardinality": "many_to_one",
        }
    )
    fill(root, claims=[*declarations(), joined])
    expected = "join field:bi/marts/customer_regions/customer_key = field:dw/sales/customers/customer_key (many_to_one)"

    answers = [
        call_tool("atlas_about", {"key": key})
        for key in ("dataset:bi/marts/customer_regions", "dataset:dw/sales/customers")
    ]

    assert [lines_with(text, expected) for text in answers] == [
        [f'{expected} | {joined.id} unverified by script test, reported by the data team: "stated in a meeting"']
    ] * 2


def build_churn() -> Payload:
    return concept("churn")


def build_meaning(asset: Payload, match: str, **details: object) -> Payload:
    return {"kind": "meaning", "asset": asset, "concept": build_churn(), "match": match, **details}


def build_join(left: Payload, right: Payload, cardinality: str) -> Claim:
    return reported({"kind": "relationship", "left": [left], "right": [right], "cardinality": cardinality})


def build_rejected_churn_meaning() -> Claim:
    return reported(build_meaning(field("crm", "public", "customer", "postal_code"), "related"))


def build_stale_churn_meaning() -> Claim:
    return read_in_code(
        build_meaning(field("crm", "public", "customer", "deleted_at"), "related"),
        "crm:notes.md",
        3,
        "deleted means churned",
    )


def build_churn_claims() -> list[Claim]:
    """
    A churn concept stored, in recorded order, by a related, a broader, a narrower and an exact asset, with a formula
    over warehouse fields. The customer table requires a soft-delete rule, the warehouse table inherits a required
    rule from its system and holds the soft-delete rule. Two joins link the listed tables and one leads elsewhere.
    """
    churned_at = field("dw", "sales", "customers", "churned_at")
    status = field("crm", "public", "customer", "status")
    return [
        *declarations(),
        reported({"kind": "field", "ref": churned_at, "data_type": "timestamp"}),
        reported({"kind": "field", "ref": status, "data_type": "varchar(10)"}),
        reported({"kind": "concept", "ref": build_churn(), "definition": "A customer who stopped buying."}),
        reported({"kind": "concept", "ref": concept("voluntary-churn"), "definition": "Churn the customer chose."}),
        reported({"kind": "name", "subject": build_churn(), "name": "attrition"}),
        reported(
            {
                "kind": "concept_relation",
                "subject": concept("voluntary-churn"),
                "relation": "narrower_than",
                "other": build_churn(),
            }
        ),
        reported(
            {
                "kind": "concept_relation",
                "subject": build_churn(),
                "relation": "attribute_of",
                "other": concept("customer"),
            }
        ),
        reported(
            {
                "kind": "meaning",
                "asset": field("bi", "marts", "customer_regions", "value_band"),
                "concept": concept("voluntary-churn"),
                "match": "exact",
            }
        ),
        reported({"kind": "meaning", "asset": churned_at, "concept": concept("voluntary-churn"), "match": "broader"}),
        reported(build_meaning(field("erp", "main", "clients", "client_no"), "related")),
        reported(build_meaning(dataset("bi", "marts", "customer_regions"), "broader")),
        reported(build_meaning(status, "narrower", restriction="status = 2")),
        reported(build_meaning(churned_at, "exact")),
        build_rejected_churn_meaning(),
        reported(
            {
                "kind": "formula",
                "concept": build_churn(),
                "expression": "count(churned_at) / count(customer_key)",
                "inputs": [churned_at, field("dw", "sales", "customers", "customer_key")],
            }
        ),
        reported(
            {
                "kind": "rule",
                "ref": rule("current-rows-only"),
                "description": "Old versions of a row stay in the warehouse.",
                "expression": "is_current = 1",
            }
        ),
        reported(
            {
                "kind": "rule_scope",
                "rule": rule("exclude-deleted-records"),
                "scope": dataset("crm", "public", "customer"),
                "status": "required",
            }
        ),
        reported(
            {
                "kind": "rule_scope",
                "rule": rule("exclude-deleted-records"),
                "scope": dataset("dw", "sales", "customers"),
                "status": "holds",
            }
        ),
        reported(
            {"kind": "rule_scope", "rule": rule("current-rows-only"), "scope": system("dw"), "status": "required"}
        ),
        build_join(
            field("bi", "marts", "customer_regions", "customer_key"),
            field("dw", "sales", "customers", "customer_key"),
            "many_to_one",
        ),
        build_join(
            field("crm", "public", "customer", "id"), field("dw", "sales", "customers", "customer_key"), "one_to_many"
        ),
        build_join(
            field("dw", "staging", "customer_raw", "id"), field("crm", "public", "customer", "id"), "one_to_one"
        ),
        reported(
            {
                "kind": "gap",
                "subject": field("bi", "marts", "customer_regions", "region_code"),
                "missing": "meaning",
                "cause": "not_parsed",
            }
        ),
        reported(
            {
                "kind": "gap",
                "subject": field("dw", "staging", "customer_raw", "id"),
                "missing": "meaning",
                "cause": "not_parsed",
            }
        ),
        build_stale_churn_meaning(),
    ]


@pytest.fixture
def build_churn_atlas(data_dir: Path) -> Path:
    claims = build_churn_claims()
    rejection = Rejected(
        outcome="rejected",
        claim=build_rejected_churn_meaning().id,
        producer=verifier(),
        recorded=recorded(),
        reason=Reason.wrong_thing,
    )
    later = Reading(
        readers=read_by_extractor(),
        document="crm:notes.md",
        revision="00000000000000ff",
        producer=Script(kind="script", name="add-sources"),
        recorded=recorded() + timedelta(hours=1),
    )
    with Atlases() as atlases, atlases.open_with_project(data_dir).writer.begin() as connection:
        add_cited_revisions(connection, claims, [later])
        add_records(connection, build_test_project().id, claims, [rejection], [later])
    return data_dir


def list_facts_under(text: str, header: str) -> list[str]:
    """The fact of each indented line after a header line, up to the next header."""
    lines = text.splitlines()
    start = lines.index(header) + 1
    end = next((position for position in range(start, len(lines)) if not lines[position].startswith("  ")), len(lines))
    return [line.split(" | ", 1)[0] for line in lines[start:end]]


def call_with_settings(data_dir: Path, settings: AtlasSettings, name: str, arguments: Mapping[str, object]) -> str:
    server = ServerSettings(data_dir=data_dir, vexicon_requirement="vexicon[mcp]==0.0.0", atlas=settings)

    async def call() -> CallToolResult:
        async with Client(build_server(server)) as client:
            return await client.call_tool(name, dict(arguments))

    match asyncio.run(call()).content:
        case [TextContent(text=text)]:
            return text
        case other:
            pytest.fail(f"expected one text, got {other}")


def test_concept_shows_its_parts_in_order(call_tool: ToolCaller, build_churn_atlas: Path) -> None:
    """
    Arrange: a concept with a name, relations, a formula, stored assets, rules, joins and a gap.
    Act: ask for the concept.
    Assert: the header lines come in the fixed order, the definition first with the declaration, and the count of
    rejected claims last.
    """
    text = call_tool("atlas_concept", {"key": "concept:churn"})

    lines = text.splitlines()
    assert [line for line in lines if not line.startswith(("  ", "("))] == [
        "definition:",
        "glossary:",
        "relations:",
        "formula:",
        "stored in:",
        "rules:",
        "joins:",
        "not known:",
    ]
    assert list_facts_under(text, "definition:") == [
        "  declared concept:churn: A customer who stopped buying.",
        "  concept:churn is named 'attrition'",
    ]
    assert list_facts_under(text, "relations:") == [
        "  concept:voluntary-churn narrower_than concept:churn (2 assets store concept:voluntary-churn)",
        "  concept:churn attribute_of concept:customer",
    ]
    assert list_facts_under(text, "formula:") == [
        "  concept:churn = count(churned_at) / count(customer_key) over field:dw/sales/customers/churned_at, "
        "field:dw/sales/customers/customer_key"
    ]
    assert all(" unverified by script test, reported by the data team" in line for line in lines[1:3])


def test_concept_groups_its_assets_by_match_with_type_and_restriction(
    call_tool: ToolCaller, build_churn_atlas: Path
) -> None:
    """
    Arrange: a concept stored by a related, a broader, a narrower and an exact asset, recorded in that order, and a
    related asset whose claim is stale.
    Act: ask for the concept.
    Assert: the assets come exact, narrower, broader, related, each field with its data type and the narrower
    match with its restriction; the stale claim is listed, as the export lists it.
    """
    text = call_tool("atlas_concept", {"key": "concept:churn"})

    assert list_facts_under(text, "stored in:") == [
        "  exact field:dw/sales/customers/churned_at type timestamp",
        "  narrower field:crm/public/customer/status type varchar(10) where status = 2",
        "  broader dataset:bi/marts/customer_regions",
        "  related field:crm/public/customer/deleted_at type text",
        "  related field:erp/main/clients/client_no type text",
    ]


def test_concept_lists_required_rules_and_counts_those_that_hold(
    call_tool: ToolCaller, build_churn_atlas: Path
) -> None:
    """
    Arrange: a soft-delete rule required on a customer table and holding on a warehouse table, and a rule that the
    warehouse table inherits from its system.
    Act: ask for a concept that both tables store.
    Assert: the own and the inherited required rules with their expressions, and one line that counts the rule
    that holds.
    """
    text = call_tool("atlas_concept", {"key": "concept:churn"})

    assert list_facts_under(text, "rules:") == [
        "  dataset:dw/sales/customers requires rule:current-rows-only [is_current = 1]",
        "  dataset:crm/public/customer requires rule:exclude-deleted-records [deleted_at is null]",
        "  (1 rules that hold left out)",
    ]


def test_concept_lists_direct_joins_among_its_datasets_from_the_many_side(
    call_tool: ToolCaller, build_churn_atlas: Path
) -> None:
    """
    Arrange: a many_to_one join from a mart to the warehouse, a one_to_many join from the customer table to the
    warehouse, and a join from the customer table to a raw copy that stores nothing of the concept.
    Act: ask for the concept.
    Assert: the two joins among its datasets, each from the many side, and not the join to the raw copy.
    """
    text = call_tool("atlas_concept", {"key": "concept:churn"})

    assert list_facts_under(text, "joins:") == [
        "  join field:dw/sales/customers/customer_key = field:crm/public/customer/id (many_to_one)",
        "  join field:bi/marts/customer_regions/customer_key = field:dw/sales/customers/customer_key (many_to_one)",
    ]
    assert lines_with(text, "customer_raw") == []


def test_concept_names_what_is_not_known(call_tool: ToolCaller, build_churn_atlas: Path) -> None:
    """
    Arrange: a gap of meaning on a mart column, one on a raw copy, and a concept that nothing stores.
    Act: ask for the stored concept and for the concept that nothing stores.
    Assert: the gap on the mart that stores the concept, not the raw copy; for the other, no asset and no formula.
    """
    stored = call_tool("atlas_concept", {"key": "concept:churn"})
    unstored = call_tool("atlas_concept", {"key": "concept:customer"})

    assert list_facts_under(stored, "not known:") == [
        "  field:bi/marts/customer_regions/region_code has no known meaning (not_parsed)"
    ]
    assert list_facts_under(unstored, "not known:") == ["  no field or dataset stores this concept", "  no formula"]
    assert "stored in:" not in unstored.splitlines()


def test_concept_leaves_out_rejected_claims_and_shows_stale_ones(
    call_tool: ToolCaller, build_churn_atlas: Path
) -> None:
    """
    Arrange: a rejected meaning of the concept, and a meaning from a note that a later revision dropped.
    Act: ask for the concept.
    Assert: the rejected asset is not listed, the stale meaning is listed with its state stale, as the export lists
    it, and the last line counts the one rejected claim.
    """
    text = call_tool("atlas_concept", {"key": "concept:churn"})
    state = call_tool(
        "atlas_query",
        {"sql": "select state from claim where id = :id", "parameters": {"id": build_stale_churn_meaning().id}},
    )

    assert lines_with(text, "postal_code") == []
    (stale,) = lines_with(text, "field:crm/public/customer/deleted_at")
    assert f"{build_stale_churn_meaning().id} stale" in stale
    assert state.splitlines() == ["state", "stale"]
    assert text.splitlines()[-1] == "(1 rejected claims left out)"


def test_concept_refuses_a_key_of_another_kind(call_tool: ToolCaller, build_churn_atlas: Path) -> None:
    """
    Arrange: an atlas with a declared dataset.
    Act: ask for the dataset as a concept.
    Assert: the error says to call atlas_about.
    """
    with pytest.raises(ToolError, match=r"is not a concept\. Call atlas_about"):
        call_tool("atlas_concept", {"key": "dataset:dw/sales/customers"})


def test_concept_assets_are_cut_and_say_how_to_narrow(data_dir: Path, build_churn_atlas: Path) -> None:
    """
    Arrange: a concept stored by five assets, one of them by a stale claim, and a server whose concept results
    list one asset.
    Act: ask for the concept.
    Assert: the exact asset, a line that says how to select the rest from the meaning table, and rules only for the
    dataset of the listed asset.
    """
    text = call_with_settings(data_dir, AtlasSettings(listed_assets=1), "atlas_concept", {"key": "concept:churn"})

    assert list_facts_under(text, "stored in:") == ["  exact field:dw/sales/customers/churned_at type timestamp"]
    cut = text.splitlines()[text.splitlines().index("rules:") - 1]
    assert cut.startswith("(4 more lines cut. Select from the meaning table with atlas_query where concept = :concept")
    assert '{"concept": "concept:churn"}' in cut
    assert lines_with(text, "requires rule:exclude-deleted-records") == []
