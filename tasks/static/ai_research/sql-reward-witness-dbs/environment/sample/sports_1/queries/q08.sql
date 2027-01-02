SELECT q.c1, q.c2 FROM (SELECT t.id, (SELECT AVG(x.home_goals) FROM matches x WHERE x.home_team_id = t.id) AS v FROM teams t) AS q(c1, c2) WHERE q.c2 <= 4
