SELECT student_id, COUNT(*) FROM enrollments WHERE enrolled_on >= DATE '2025-12-03' GROUP BY student_id HAVING COUNT(*) >= 2
