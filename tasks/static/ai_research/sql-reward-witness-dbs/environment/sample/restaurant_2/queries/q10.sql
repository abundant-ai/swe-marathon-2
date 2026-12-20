SELECT id, CASE WHEN tip > 61.71 THEN 'high' WHEN tip IS NULL THEN 'none' ELSE 'low' END, COALESCE(guests, 6) FROM orders
