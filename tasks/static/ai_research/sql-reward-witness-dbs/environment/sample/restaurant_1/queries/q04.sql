SELECT oi.id, dt.seats FROM order_items oi JOIN orders o ON oi.order_id = o.id JOIN dining_tables dt ON o.table_id = dt.id WHERE (o.tip > 10.00 OR o.guests > 8)
