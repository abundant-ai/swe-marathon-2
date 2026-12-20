SELECT COUNT(*) AS n, COUNT(DISTINCT q.c2) AS d FROM (SELECT author_id, COUNT(pages), AVG(pages), COUNT(*) FROM books GROUP BY author_id) AS q(c1, c2, c3, c4)
