SELECT e.id, t.hired_on FROM enrollments e JOIN courses c ON e.course_id = c.id JOIN teachers t ON c.teacher_id = t.id WHERE (c.title = 'gamma' OR c.starts_on < DATE '2025-11-07') AND c.credits > 5
