SELECT p.id, t.founded_on FROM players p JOIN teams t ON p.team_id = t.id WHERE (t.founded_on >= DATE '2002-05-02' OR t.founded_on < DATE '1925-06-28') AND t.founded_on > DATE '1937-12-30'
