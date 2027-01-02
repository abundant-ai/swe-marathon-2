WITH q(c1, c2, c3) AS (SELECT id, NULLIF(qty, 7), COALESCE(NULLIF(qty, 7), 0) FROM order_items) SELECT q.c3, COUNT(*) AS n FROM q GROUP BY q.c3
