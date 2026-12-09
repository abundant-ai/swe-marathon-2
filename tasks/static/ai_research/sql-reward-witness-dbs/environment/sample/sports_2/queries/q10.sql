SELECT COUNT(*) AS n, COUNT(DISTINCT q.c1) AS d FROM (SELECT m.id, v.indoor FROM matches m LEFT JOIN venues v ON v.id = m.venue_id WHERE (m.home_goals <> 7 OR m.home_goals >= 2)) AS q(c1, c2)
