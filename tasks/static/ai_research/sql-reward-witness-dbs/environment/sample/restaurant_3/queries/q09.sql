SELECT staff_id, COUNT(*) FROM shifts WHERE work_on > DATE '2025-08-03' AND hours <= 10 GROUP BY staff_id HAVING COUNT(*) >= 2
