import json
from pathlib import Path

from tests.atlas_db import locate_project
from tests.atlas_payloads import Payload, field, system
from tests.conftest import ToolCaller
from tests.test_atlas_export import entity, exported, from_script, held, shop
from tests.test_atlas_open_lists import exported_entities


def shop_rows() -> str:
    """A relational shop with one table whose columns state nullability and defaults."""
    rows: list[Payload] = [
        {"kind": "system", "system": "shop", "system_kind": "relational_database", "product": "SQL Server"},
        {"kind": "dataset", "system": "shop", "path": ["sales", "orders"]},
        {
            "kind": "field",
            "system": "shop",
            "path": ["sales", "orders"],
            "field": "id",
            "data_type": "int",
            "nullable": False,
        },
        {
            "kind": "field",
            "system": "shop",
            "path": ["sales", "orders"],
            "field": "status",
            "data_type": "varchar(10)",
            "nullable": True,
            "default_value": "'open'",
        },
    ]
    return "\n".join(json.dumps(row) for row in rows) + "\n"


def test_a_field_states_nullable_and_default_and_a_column_exports_them(tmp_path: Path, call_tool: ToolCaller) -> None:
    """
    Arrange: a relational system and a rows file whose columns give nullability and a default.
    Act: import it, look up a column, and export the atlas.
    Assert: the lookup shows the data type, the nullability and the default of the field declaration; the export
    passes validation and each column holds isNullable and default_value; no rule or open field value holds them.
    """
    base = {"project": locate_project(call_tool, tmp_path)}
    call_tool(
        "atlas_declare",
        {
            **base,
            "statements": [{"kind": "system", "ref": system("shop")}],
            "origin": "user",
            "content": "shop is our order database.",
            "agent": "claude",
            "model": "opus",
        },
    )
    rows = tmp_path / "shop.jsonl"
    rows.write_text(shop_rows(), encoding="utf-8")
    call_tool("atlas_import_catalog", {**base, "rows_file": str(rows)})

    about = call_tool("atlas_about", {"key": "field:shop/sales/orders/status"})
    entities = exported_entities(call_tool, tmp_path / "atlas.zip")
    held_values = call_tool(
        "atlas_query",
        {"sql": "select count(*) from open_field union all select count(*) from rule_scope", "parameters": {}},
    )

    assert "declared field:shop/sales/orders/status (varchar(10), null, default 'open')" in about
    status = entities["field:shop/sales/orders/status"].attributes
    key = entities["field:shop/sales/orders/id"].attributes
    assert (status["isNullable"], status["default_value"]) == (True, "'open'")
    assert key["isNullable"] is False
    assert "default_value" not in key
    assert held_values.splitlines()[1:] == ["0", "0"]


def test_a_field_of_another_kind_of_system_exports_nullable_and_default_as_its_own_attributes() -> None:
    """
    Arrange: a field of a system without a kind, declared NOT NULL with a default.
    Act: export it.
    Assert: the field entity holds is_nullable and default_value.
    """
    declared = from_script(
        {
            "kind": "field",
            "ref": field("crm", "public", "customer", "region"),
            "data_type": "text",
            "nullable": False,
            "default_value": "'none'",
        }
    )

    export = exported(*(held(claim) for claim in [*shop(), declared]))

    attributes = entity(export, "field:crm/public/customer/region").attributes
    assert (attributes["is_nullable"], attributes["default_value"]) == (False, "'none'")
