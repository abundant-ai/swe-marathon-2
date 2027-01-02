SELECT p.id, v.capacity FROM players p JOIN teams t ON p.team_id = t.id JOIN venues v ON t.home_id = v.id WHERE (t.name = 'omega' AND t.code LIKE 'TM%' OR t.name LIKE 'om%')
