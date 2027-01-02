WITH q(c1, c2, c3, c4) AS (SELECT COUNT(*), MIN(capacity), MAX(capacity), AVG(capacity) FROM rooms WHERE capacity <= 13 AND capacity < 88) SELECT q.c1, COUNT(*) AS n FROM q GROUP BY q.c1
