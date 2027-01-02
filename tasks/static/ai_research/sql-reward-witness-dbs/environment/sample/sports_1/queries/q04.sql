SELECT p.id FROM players p WHERE (SELECT COUNT(*) FROM injuries x WHERE x.player_id = p.id AND x.since_on >= DATE '2024-10-27' AND x.until_on <> DATE '2025-10-12') < 2
