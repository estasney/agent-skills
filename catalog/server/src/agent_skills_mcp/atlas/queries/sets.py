from sqlalchemy import Select, bindparam, func, select
from typing_extensions import TypeForm

from agent_skills_mcp.atlas.orm.base import JSONSQLAdapter


def build_set[T: (str, int)](name: str, values: TypeForm[list[T]]) -> Select[T]:
    rows = func.json_each(bindparam(name, type_=JSONSQLAdapter(values))).table_valued("value")
    return select(rows.c.value)
