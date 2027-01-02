SELECT o.id, s.role FROM orders o LEFT JOIN staff s ON s.id = o.waiter_id
