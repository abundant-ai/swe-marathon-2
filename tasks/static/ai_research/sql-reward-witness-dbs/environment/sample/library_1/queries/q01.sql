SELECT COUNT(*) AS n, COUNT(DISTINCT q.c2) AS d FROM (SELECT member_id, COUNT(*) FROM holds WHERE queue_no > 5 GROUP BY member_id HAVING COUNT(*) >= 2) AS q(c1, c2)
