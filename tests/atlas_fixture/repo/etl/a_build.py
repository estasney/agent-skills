from sqlalchemy import Connection, text


def build_order_work(connection: Connection, table: str) -> None:
    """Create the temporary work table of the orders."""
    connection.execute(
        text(f"create temporary table {table} as select order_id, customer_id, gross_amount, discount from shop.orders")
    )
