CREATE VIEW staging.order_net AS
SELECT o.order_id,
       o.order_day,
       o.currency,
       o.amount - COALESCE(r.amount, 0) AS net_amount
FROM raw.orders AS o
LEFT JOIN raw.refunds AS r ON r.order_id = o.order_id;
