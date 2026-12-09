SELECT t.id, t.home_id FROM teams t WHERE EXISTS (SELECT 1 FROM matches m WHERE m.home_team_id = t.id AND m.home_goals <> 2)
