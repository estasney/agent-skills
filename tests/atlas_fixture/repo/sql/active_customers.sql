create view shop.active_customers as
select id, name
from shop.customers
where deleted_at is null;
