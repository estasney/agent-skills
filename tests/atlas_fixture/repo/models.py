from decimal import Decimal

from sqlalchemy import Numeric
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """The base of the ORM models of the shop."""


class OrderTotal(Base):
    """The net order value of each customer."""

    __tablename__ = "order_totals"
    __table_args__ = ({"schema": "shop"},)

    customer_id: Mapped[int] = mapped_column(primary_key=True)
    net_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
