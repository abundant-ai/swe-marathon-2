SELECT id, CASE WHEN wage > 22.00 THEN 'high' WHEN wage IS NULL THEN 'none' ELSE 'low' END, COALESCE(role, 'waiter') FROM staff
