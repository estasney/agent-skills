from sqlalchemy import text
from sqlalchemy.orm import Session

from ..models import OrderTotal


def load_order_totals(session: Session, query: str) -> None:
    """Run the order totals query and insert each row into shop.order_totals."""
    for customer_id, net_amount in session.execute(text(query)).all():
        session.add(OrderTotal(customer_id=customer_id, net_amount=net_amount))
