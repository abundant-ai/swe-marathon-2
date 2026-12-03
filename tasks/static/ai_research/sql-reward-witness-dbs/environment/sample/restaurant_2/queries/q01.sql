SELECT o.id, oi.id FROM orders o FULL JOIN order_items oi ON oi.order_id = o.id AND oi.qty >= 5
