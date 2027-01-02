SELECT id, CASE WHEN seats > 120 THEN 'high' WHEN seats IS NULL THEN 'none' ELSE 'low' END, COALESCE(name, 'Hill') FROM branches
