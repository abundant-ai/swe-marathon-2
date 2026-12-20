SELECT e.id, s.born_on FROM enrollments e JOIN students s ON e.student_id = s.id WHERE NOT s.boarder
