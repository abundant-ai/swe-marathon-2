SELECT m.id, COUNT(h.member_id) FROM members m LEFT JOIN holds h ON h.member_id = m.id GROUP BY m.id
