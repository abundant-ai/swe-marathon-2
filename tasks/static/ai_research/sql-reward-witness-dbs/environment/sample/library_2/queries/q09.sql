SELECT h.id, b.code FROM holds h JOIN members m ON h.member_id = m.id JOIN branches b ON m.branch_id = b.id WHERE m.joined_on <= DATE '2017-09-20' AND m.joined_on < DATE '2017-09-20'
