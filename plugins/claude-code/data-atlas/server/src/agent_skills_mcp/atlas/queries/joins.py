from sqlalchemy import ColumnElement
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql import operators
from sqlalchemy.sql.compiler import SQLCompiler
from sqlalchemy.sql.expression import Join, UnaryExpression


class CrossJoin(Join):
    inherit_cache = True


@compiles(CrossJoin)
def render_cross_join(join: CrossJoin, compiler: SQLCompiler, **options: object) -> str:
    sides = {**options, "asfrom": True}
    joined = f"{compiler.process(join.left, **sides)} CROSS JOIN {compiler.process(join.right, **sides)}"
    match join.onclause:
        case None:
            return joined
        case condition:
            return f"{joined} ON {compiler.process(condition, **{**options, 'asfrom': False})}"


def prevent_index_use(value: InstrumentedAttribute[str]) -> ColumnElement[str]:
    return UnaryExpression(value.expression, operator=operators.custom_op[str]("+"), type_=value.type)
