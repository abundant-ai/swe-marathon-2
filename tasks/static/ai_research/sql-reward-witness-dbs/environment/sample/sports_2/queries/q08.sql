SELECT player_id, COUNT(*), COUNT(match_id), SUM(minute_no) FROM goals GROUP BY player_id
