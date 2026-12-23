from sqlalchemy import ColumnElement, Integer, cast, func
from sqlalchemy.orm import InstrumentedAttribute


def build_number_order(ids: ColumnElement[str] | InstrumentedAttribute[str]) -> ColumnElement[int]:
    return cast(func.substr(ids, 2), Integer)
