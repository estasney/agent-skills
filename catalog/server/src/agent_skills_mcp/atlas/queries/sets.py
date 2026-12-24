from sqlalchemy import Select, bindparam, func, select

from agent_skills_mcp.atlas.orm.base import JSONSQLAdapter


def build_set[T: (str, int)](name: str, kind: type[T]) -> Select[T]:
    rows = func.json_each(bindparam(name, type_=JSONSQLAdapter(list[kind]))).table_valued("value")
    return select(rows.c.value)
