SELECT r.id FROM rooms r WHERE EXISTS (SELECT 1 FROM courses c WHERE c.room_id = r.id AND NOT EXISTS (SELECT 1 FROM enrollments e WHERE e.course_id = c.id))
