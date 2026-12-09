from sqlalchemy.orm import Session

from .a_build import build_order_work
from .b_adjust import adjust_order_work
from .c_query import order_totals_query
from .d_load import load_order_totals
from .e_cleanup import drop_order_work


def run(session: Session) -> None:
    """Load the order totals through the work table."""
    table = "tmp_order_work"
    connection = session.connection()
    build_order_work(connection, table)
    adjust_order_work(connection, table)
    query = order_totals_query(table)
    load_order_totals(session, query)
    drop_order_work(connection, table)
