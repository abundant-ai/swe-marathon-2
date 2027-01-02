SELECT id, COUNT(*) OVER (ORDER BY guests) AS upto FROM orders
