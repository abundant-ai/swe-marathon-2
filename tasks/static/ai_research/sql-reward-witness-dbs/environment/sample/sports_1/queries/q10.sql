WITH q(c1, c2) AS (SELECT m.id, t.home_id FROM matches m JOIN teams t ON m.home_team_id = t.id WHERE t.code LIKE 'TM%') SELECT q.c2, COUNT(*) AS n FROM q GROUP BY q.c2
