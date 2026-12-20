SELECT t.id, c.id FROM teachers t LEFT JOIN courses c ON c.teacher_id = t.id AND c.credits >= 3 AND c.starts_on > DATE '2025-02-27'
