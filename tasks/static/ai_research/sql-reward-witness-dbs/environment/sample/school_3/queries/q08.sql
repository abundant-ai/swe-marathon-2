WITH q(c1, c2, c3) AS (SELECT id, NULLIF(grade, 40), COALESCE(NULLIF(grade, 40), 0) FROM enrollments) SELECT q.c2, COUNT(*) AS n FROM q GROUP BY q.c2
