import json
from datetime import UTC, datetime

import pytest

from agent_skills_mcp.atlas.boundary import Refused
from agent_skills_mcp.atlas.catalog import Imported, RowsFile, parse_catalog
from agent_skills_mcp.atlas.claims import Passage, Script
from agent_skills_mcp.atlas.refs import SystemRef, key_of
from tests.atlas_payloads import Payload, dataset, field, parse, system


def rows_file(*rows: Payload | str) -> str:
    return "\n".join(row if isinstance(row, str) else json.dumps(row) for row in rows)


def shop_rows() -> list[Payload]:
    """Two schemas, a foreign key on two columns, a comment, a view and a routine."""
    return [
        {"kind": "dataset", "system": "shop", "path": ["crm", "store"], "description": "One physical store."},
        {"kind": "field", "system": "shop", "path": ["crm", "store"], "field": "region", "data_type": "char(2)"},
        {"kind": "field", "system": "shop", "path": ["crm", "store"], "field": "store_no", "data_type": "integer"},
        {"kind": "dataset", "system": "shop", "path": ["sales", "orders"], "description": None},
        {"kind": "field", "system": "shop", "path": ["sales", "orders"], "field": "region", "data_type": "char(2)"},
        {"kind": "field", "system": "shop", "path": ["sales", "orders"], "field": "store_no", "data_type": "integer"},
        {
            "kind": "foreign_key",
            "system": "shop",
            "path": ["sales", "orders"],
            "fields": ["region", "store_no"],
            "target_path": ["crm", "store"],
            "target_fields": ["region", "store_no"],
        },
        {
            "kind": "dataset",
            "system": "shop",
            "path": ["sales", "open_orders"],
            "definition": "select * from sales.orders where closed_at is null",
        },
        {
            "kind": "routine",
            "system": "shop",
            "path": ["sales", "close_orders"],
            "definition": "update sales.orders set closed_at = now()",
        },
    ]


def rows_of(name: str, revision: str) -> RowsFile:
    return RowsFile(document=f"catalogs/{name}.jsonl", revision=revision, system=SystemRef.model_validate(system(name)))


def run(content: str, recorded: datetime, file: RowsFile | None = None) -> Imported | Refused:
    """The atlas declares the system `shop` and nothing else. The file is revision `r1` of the shop catalog."""
    return parse_catalog(
        content,
        rows_of("shop", "r1") if file is None else file,
        {"system:shop"},
        Script(kind="script", name="catalog-import"),
        recorded,
    )


def first_of_december() -> datetime:
    return datetime(2026, 12, 1, tzinfo=UTC)


def imported(result: Imported | Refused) -> Imported:
    match result:
        case Imported():
            return result
        case Refused(problems=problems):
            pytest.fail(f"expected an import, got {problems}")


def problems_of(result: Imported | Refused) -> tuple[str, ...]:
    match result:
        case Refused(problems=problems):
            return problems
        case Imported():
            return ()


def test_catalog_becomes_declarations_types_comments_and_a_foreign_key() -> None:
    """
    Arrange: a catalog of two schemas with a commented table and a foreign key on two columns.
    Act: import it.
    Assert: the columns are declared with their types, the comment is a description, and the foreign key is one
    foreign key statement that pairs both columns in key order, and no join.
    """
    statements = [claim.statement for claim in imported(run(rows_file(*shop_rows()), first_of_december())).claims]

    assert (
        parse({"kind": "field", "ref": field("shop", "crm", "store", "region"), "data_type": "char(2)"}) in statements
    )
    assert parse(
        {"kind": "description", "subject": dataset("shop", "crm", "store"), "text": "One physical store."}
    ) in (statements)
    assert [statement for statement in statements if statement.kind in {"relationship", "foreign_key"}] == [
        parse(
            {
                "kind": "foreign_key",
                "fields": [field("shop", "sales", "orders", "region"), field("shop", "sales", "orders", "store_no")],
                "references": [field("shop", "crm", "store", "region"), field("shop", "crm", "store", "store_no")],
            }
        )
    ]


def test_definitions_are_handed_over_and_kept_out_of_the_statements() -> None:
    """
    Arrange: a catalog with a view and a routine that carry their SQL.
    Act: import it.
    Assert: each definition comes back with the key of its subject, and no claim copies the SQL.
    """
    result = imported(run(rows_file(*shop_rows()), first_of_december()))

    assert [(key_of(definition.subject), definition.text) for definition in result.definitions] == [
        ("dataset:shop/sales/open_orders", "select * from sales.orders where closed_at is null"),
        ("process:system:shop/sales/close_orders", "update sales.orders set closed_at = now()"),
    ]
    assert all("closed_at" not in claim.statement.model_dump_json() for claim in result.claims)


def test_evidence_is_a_short_passage_of_the_rows_file() -> None:
    """
    Arrange: the shop catalog, whose view row carries its SQL.
    Act: import it.
    Assert: each claim cites its line of the rows file at its revision with a quote copied from that line, and the
    view is declared by a quote of its kind and path, not of its SQL.
    """
    content = rows_file(*shop_rows())
    lines = content.splitlines()

    claims = imported(run(content, first_of_december())).claims

    for claim in claims:
        match claim.evidence:
            case Passage(document=document, revision=revision, first_line=first, last_line=last, quote=quote):
                assert (document, revision, last) == ("catalogs/shop.jsonl", "r1", first)
                assert quote in lines[first - 1]
            case other:
                pytest.fail(f"expected a passage, got {other}")
    view = next(
        claim
        for claim in claims
        if claim.statement == parse({"kind": "dataset", "ref": dataset("shop", "sales", "open_orders")})
    )
    assert view.evidence == Passage(
        kind="passage",
        document="catalogs/shop.jsonl",
        revision="r1",
        first_line=8,
        last_line=8,
        quote='"kind": "dataset", "system": "shop", "path": ["sales", "open_orders"]',
    )
    assert all(claim.producer == Script(kind="script", name="catalog-import") for claim in claims)


def test_same_file_content_gives_the_same_claim_ids_and_a_new_revision_new_ones() -> None:
    """
    Arrange: the same rows file imported twice at revision r1, a day apart, and once at revision r2.
    Act: import all three.
    Assert: both imports of r1 give the same ids, so the index stores each claim once. Revision r2 gives new ids,
    so the claims of r1 can become stale.
    """
    content = rows_file(*shop_rows())

    first = imported(run(content, first_of_december()))
    again = imported(run(content, datetime(2026, 12, 2, tzinfo=UTC)))
    revised = imported(run(content, datetime(2026, 12, 2, tzinfo=UTC), rows_of("shop", "r2")))

    assert [claim.id for claim in again.claims] == [claim.id for claim in first.claims]
    assert {claim.id for claim in revised.claims}.isdisjoint(claim.id for claim in first.claims)


@pytest.mark.parametrize(
    ("bad", "problem"),
    [
        pytest.param("not json", "line 3: Invalid JSON", id="a line that is not JSON"),
        pytest.param(
            {"kind": "trigger", "system": "shop", "path": ["crm", "store"]},
            "line 3: Input tag 'trigger' found using 'kind' does not match any of the expected tags",
            id="an unknown row type",
        ),
        pytest.param(
            {"kind": "field", "system": "shop", "path": ["crm", "store"], "field": "city", "description": ""},
            "line 3: field.description: String should have at least 1 character",
            id="an empty comment",
        ),
        pytest.param(
            {
                "kind": "foreign_key",
                "system": "shop",
                "path": ["crm", "store"],
                "fields": ["region"],
                "target_path": ["crm", "store"],
                "target_fields": ["region", "store_no"],
            },
            "line 3: foreign_key: Value error, fields and target_fields must hold the same number of names",
            id="a foreign key whose sides differ in length",
        ),
        pytest.param(
            {"kind": "field", "system": "shop", "path": ["crm", "branch"], "field": "region"},
            "line 3: dataset:shop/crm/branch is not declared",
            id="a column of a table that no row declares",
        ),
        pytest.param(
            {"kind": "field", "system": "shop", "path": ["crm", "store"], "field": "region"},
            "line 3: field:shop/crm/store/region is also declared on line 2",
            id="a column listed twice",
        ),
    ],
)
def test_bad_row_refuses_the_whole_file_and_names_its_line(bad: Payload | str, problem: str) -> None:
    """
    Arrange: a file with a table, a column, and a bad row on line 3.
    Act: import it.
    Assert: the file is refused and the problem names line 3.
    """
    content = rows_file(
        {"kind": "dataset", "system": "shop", "path": ["crm", "store"]},
        {"kind": "field", "system": "shop", "path": ["crm", "store"], "field": "region"},
        bad,
    )

    problems = problems_of(run(content, first_of_december()))

    assert any(problem in found for found in problems), problems


def test_row_of_another_system_refuses_the_file() -> None:
    """
    Arrange: the shop rows file with a blank line and then a row of the system erp.
    Act: import it.
    Assert: the file is refused at that line, because one file holds the catalog of one system.
    """
    content = rows_file(
        {"kind": "dataset", "system": "shop", "path": ["crm", "store"]},
        "",
        {"kind": "dataset", "system": "erp", "path": ["ledger"]},
    )

    assert problems_of(run(content, first_of_december())) == (
        "line 3: system erp is not system:shop, the system of this file",
    )


def test_system_that_the_atlas_does_not_declare_refuses_the_file() -> None:
    """
    Arrange: the rows file of the system erp, which the atlas does not declare.
    Act: import it.
    Assert: the file is refused with one problem, because a catalog import cannot declare a system.
    """
    content = rows_file(
        {"kind": "dataset", "system": "erp", "path": ["ledger"]},
        {"kind": "field", "system": "erp", "path": ["ledger"], "field": "amount"},
    )

    assert problems_of(run(content, first_of_december(), rows_of("erp", "r1"))) == ("system:erp is not declared",)


def test_line_separator_inside_a_comment_does_not_end_the_row() -> None:
    """
    Arrange: a rows file whose first row holds U+2028 in its comment, which `str.splitlines` treats as a line end,
    and whose second row declares a column.
    Act: import it.
    Assert: the comment keeps the character, and the column cites line 2.
    """
    content = rows_file(
        json.dumps(
            {"kind": "dataset", "system": "shop", "path": ["crm", "store"], "description": "One\u2028store."},
            ensure_ascii=False,
        ),
        {"kind": "field", "system": "shop", "path": ["crm", "store"], "field": "region"},
    )

    claims = imported(run(content, first_of_december())).claims

    column = parse({"kind": "field", "ref": field("shop", "crm", "store", "region")})
    comment = parse({"kind": "description", "subject": dataset("shop", "crm", "store"), "text": "One\u2028store."})
    assert [
        claim.evidence.first_line for claim in claims if claim.statement == column and claim.evidence.kind == "passage"
    ] == [2]
    assert comment in [claim.statement for claim in claims]


def test_form_feed_inside_a_row_refuses_only_that_line() -> None:
    """
    Arrange: a rows file whose first row holds a form feed, which `str.splitlines` treats as a line end and JSON
    does not allow, and whose second row is valid.
    Act: import it.
    Assert: the file is refused with problems on line 1 only, so the line numbers stay those of the file.
    """
    content = rows_file(
        '{"kind": "dataset", "system": "shop",\f"path": ["crm", "store"]}',
        {"kind": "field", "system": "shop", "path": ["crm", "store"], "field": "region"},
    )

    problems = problems_of(run(content, first_of_december()))

    assert problems
    assert all(problem.startswith("line 1: ") for problem in problems), problems
