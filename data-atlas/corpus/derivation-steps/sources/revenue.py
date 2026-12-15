def daily_net_revenue(read_table):
    order_net = read_table("staging.order_net")
    fx_rates = read_table("finance.fx_rates")
    merged = order_net.merge(fx_rates, on="currency")
    merged["net_revenue_eur"] = merged["net_amount"] * merged["rate_to_eur"]
    return merged
