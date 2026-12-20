SELECT member_id, COUNT(*), COUNT(back_on), SUM(fine) FROM loans GROUP BY member_id
