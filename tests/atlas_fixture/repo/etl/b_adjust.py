from sqlalchemy import Connection, text


def adjust_order_work(connection: Connection, table: str) -> None:
    """Set the net amount of each order of the work table."""
    connection.execute(text(f"alter table {table} add column net_amount numeric(12, 2)"))
    connection.execute(text(f"update {table} set net_amount = gross_amount - discount"))
