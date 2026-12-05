SELECT e.id, t.subject FROM enrollments e JOIN courses c ON e.course_id = c.id JOIN teachers t ON c.teacher_id = t.id WHERE c.credits > 2
