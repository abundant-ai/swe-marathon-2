SELECT o.id, s.role FROM orders o JOIN staff s ON o.waiter_id = s.id WHERE (s.wage <= 27.60 AND s.wage <= 36.00 OR s.name LIKE 'Ca%')
