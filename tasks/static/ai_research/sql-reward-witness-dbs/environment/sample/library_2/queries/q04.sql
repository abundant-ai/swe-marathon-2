SELECT h.id, m.premium FROM holds h JOIN members m ON h.member_id = m.id WHERE m.joined_on <= DATE '2017-09-20' AND m.joined_on < DATE '2017-04-04'
