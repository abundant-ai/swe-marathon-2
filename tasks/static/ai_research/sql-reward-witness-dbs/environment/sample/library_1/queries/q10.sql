SELECT COUNT(*) AS n, COUNT(DISTINCT q.c2) AS d FROM (SELECT h.id, b.genre FROM holds h JOIN books b ON h.book_id = b.id WHERE b.genre = 'poetry') AS q(c1, c2)
