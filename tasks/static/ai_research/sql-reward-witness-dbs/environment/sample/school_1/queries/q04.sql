WITH q(c1, c2) AS (SELECT course_id, COUNT(*) FROM enrollments WHERE enrolled_on <> DATE '2025-09-09' GROUP BY course_id HAVING COUNT(*) >= 2) SELECT q.c1, COUNT(*) AS n FROM q GROUP BY q.c1
