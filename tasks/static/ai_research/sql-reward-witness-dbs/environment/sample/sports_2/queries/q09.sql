SELECT q.c1, q.c2, q.c3 FROM (SELECT id, NULLIF(home_goals, 7), COALESCE(NULLIF(home_goals, 7), 0) FROM matches) AS q(c1, c2, c3) WHERE q.c3 <= 1
