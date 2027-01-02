SELECT m.id, COUNT(l.id) FROM members m LEFT JOIN loans l ON l.member_id = m.id GROUP BY m.id
