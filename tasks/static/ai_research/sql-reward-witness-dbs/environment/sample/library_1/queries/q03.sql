WITH totals AS (SELECT member_id, SUM(queue_no) AS total, COUNT(*) AS n FROM holds GROUP BY member_id) SELECT m.id, t.total, t.n FROM members m JOIN totals t ON t.member_id = m.id WHERE t.n >= 1
