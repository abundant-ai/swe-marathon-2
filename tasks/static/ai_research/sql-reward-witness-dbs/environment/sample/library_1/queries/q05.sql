SELECT genre, SUM(pages) FROM books GROUP BY genre HAVING SUM(pages) > 1801
