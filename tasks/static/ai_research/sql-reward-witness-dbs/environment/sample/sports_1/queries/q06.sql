SELECT team_id, COUNT(*) FROM players WHERE salary <> 318093.68 AND line_role = 'fwd' GROUP BY team_id HAVING COUNT(*) >= 2
