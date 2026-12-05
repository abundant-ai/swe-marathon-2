WITH q(c1, c2) AS (SELECT p.id, t.home_id FROM players p JOIN teams t ON p.team_id = t.id WHERE t.name LIKE 'pe%' AND t.code LIKE 'TM%') SELECT q.c1, COUNT(*) AS n FROM q GROUP BY q.c1
