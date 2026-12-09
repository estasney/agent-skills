from sqlalchemy import Connection, text


def drop_order_work(connection: Connection, table: str) -> None:
    """Drop the temporary work table."""
    connection.execute(text(f"drop table {table}"))
