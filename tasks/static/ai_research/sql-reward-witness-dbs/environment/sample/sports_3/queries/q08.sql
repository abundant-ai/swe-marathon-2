SELECT COUNT(*), MIN(home_goals), MAX(home_goals), AVG(home_goals) FROM matches WHERE (played_on <= DATE '2025-06-24' AND played_on >= DATE '2025-06-24' OR played_on <= DATE '2025-05-26')
