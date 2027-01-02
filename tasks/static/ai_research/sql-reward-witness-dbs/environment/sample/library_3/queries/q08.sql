SELECT id, NULLIF(seats, 150), COALESCE(NULLIF(seats, 150), 0) FROM branches
