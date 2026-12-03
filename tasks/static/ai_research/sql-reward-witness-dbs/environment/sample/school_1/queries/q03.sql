WITH totals AS (SELECT teacher_id, SUM(credits) AS total, COUNT(*) AS n FROM courses GROUP BY teacher_id) SELECT t.id, t.total, t.n FROM teachers t JOIN totals t ON t.teacher_id = t.id WHERE t.n >= 1
