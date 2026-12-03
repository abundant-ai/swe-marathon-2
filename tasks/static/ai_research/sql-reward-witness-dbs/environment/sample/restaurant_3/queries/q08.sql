WITH totals AS (SELECT table_id, SUM(guests) AS total, COUNT(*) AS n FROM orders GROUP BY table_id) SELECT dt.id, t.total, t.n FROM dining_tables dt JOIN totals t ON t.table_id = dt.id WHERE t.n >= 1
