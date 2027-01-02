SELECT COUNT(*) AS n, COUNT(DISTINCT q.c1) AS d FROM (SELECT id, LEAD(home_goals, 2, 0) OVER (ORDER BY away_goals, id) AS prev FROM matches) AS q(c1, c2)
