SELECT d.student_id, d.m FROM (SELECT student_id, MAX(grade) AS m FROM enrollments GROUP BY student_id) d WHERE d.m > (SELECT AVG(grade) FROM enrollments)
