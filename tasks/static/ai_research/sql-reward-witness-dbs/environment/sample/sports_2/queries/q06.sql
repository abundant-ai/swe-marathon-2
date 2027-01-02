SELECT g.id, t.home_id FROM goals g JOIN players p ON g.player_id = p.id JOIN teams t ON p.team_id = t.id WHERE p.shirt > 55
