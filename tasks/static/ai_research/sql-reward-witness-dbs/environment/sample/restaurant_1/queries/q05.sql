SELECT course, SUM(price) FROM dishes GROUP BY course HAVING SUM(price) > 19.78
