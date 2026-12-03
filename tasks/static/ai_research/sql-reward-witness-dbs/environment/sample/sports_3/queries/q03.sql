WITH q(c1, c2) AS (SELECT COUNT(*), MAX(id) FROM injuries WHERE since_on >= DATE '2025-05-10' AND since_on < DATE '2025-11-05') SELECT q.c2, COUNT(*) AS n FROM q GROUP BY q.c2
