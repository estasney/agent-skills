def order_totals_query(table: str) -> str:
    """The query that sums the net amount of each customer in the work table."""
    return f"select customer_id, sum(net_amount) as net_amount from {table} group by customer_id"
