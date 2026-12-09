SELECT teacher_id, COUNT(*) FROM courses WHERE starts_on < DATE '2026-10-29' GROUP BY teacher_id HAVING COUNT(*) >= 1
