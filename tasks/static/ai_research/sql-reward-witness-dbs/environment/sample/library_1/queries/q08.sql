SELECT h.id, m.branch_id FROM holds h JOIN members m ON h.member_id = m.id WHERE m.premium = FALSE
