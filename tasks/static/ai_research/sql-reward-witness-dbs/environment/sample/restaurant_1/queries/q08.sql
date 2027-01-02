SELECT id, NULLIF(hours, 8), COALESCE(NULLIF(hours, 8), 0) FROM shifts
