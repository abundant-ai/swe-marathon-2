SELECT oi.id, dt.outdoor FROM order_items oi JOIN orders o ON oi.order_id = o.id JOIN dining_tables dt ON o.table_id = dt.id WHERE o.tip < 447.16 AND o.guests <> 4
