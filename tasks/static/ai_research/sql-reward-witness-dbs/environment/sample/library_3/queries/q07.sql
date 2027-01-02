WITH q(c1, c2, c3, c4) AS (SELECT COUNT(*), MIN(seats), MAX(seats), AVG(seats) FROM branches WHERE name = 'Ridge' AND name = 'Quay' AND seats <> 60) SELECT q.c1, COUNT(*) AS n FROM q GROUP BY q.c1
