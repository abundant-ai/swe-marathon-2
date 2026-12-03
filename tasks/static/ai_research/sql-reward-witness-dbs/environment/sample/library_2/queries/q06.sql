SELECT b.id FROM branches b LEFT JOIN members m ON m.branch_id = b.id WHERE m.id IS NULL
