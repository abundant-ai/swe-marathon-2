SELECT t.id, (SELECT SUM(x.salary) FROM players x WHERE x.team_id = t.id AND x.shirt <= 19) AS v FROM teams t
