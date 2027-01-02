-- sports_2
CREATE TABLE venues (
    id INTEGER PRIMARY KEY,
    name VARCHAR NOT NULL,
    capacity INTEGER CHECK (capacity BETWEEN 100 AND 90000),
    indoor BOOLEAN
);
CREATE TABLE teams (
    id INTEGER PRIMARY KEY,
    name VARCHAR NOT NULL,
    code VARCHAR,
    founded_on DATE,
    home_id INTEGER NOT NULL REFERENCES venues (id)
);
CREATE TABLE players (
    id INTEGER PRIMARY KEY,
    team_id INTEGER REFERENCES teams (id),
    name VARCHAR NOT NULL,
    shirt INTEGER CHECK (shirt >= 1 AND shirt <= 99),
    line_role VARCHAR NOT NULL CHECK (line_role IN ('gk', 'def', 'mid', 'fwd')),
    salary DECIMAL(10,2) CHECK (salary BETWEEN 0 AND 900000)
);
CREATE TABLE matches (
    id INTEGER PRIMARY KEY,
    home_team_id INTEGER NOT NULL REFERENCES teams (id),
    venue_id INTEGER REFERENCES venues (id),
    played_on DATE NOT NULL CHECK (played_on BETWEEN DATE '2024-01-01' AND DATE '2026-12-31'),
    home_goals INTEGER CHECK (home_goals BETWEEN 0 AND 15),
    away_goals INTEGER NOT NULL CHECK (away_goals BETWEEN 0 AND 15)
);
CREATE TABLE goals (
    id INTEGER PRIMARY KEY,
    match_id INTEGER REFERENCES matches (id),
    player_id INTEGER REFERENCES players (id),
    minute_no INTEGER NOT NULL CHECK (minute_no >= 1),
    penalty BOOLEAN
);
CREATE TABLE injuries (
    id INTEGER PRIMARY KEY,
    player_id INTEGER REFERENCES players (id),
    since_on DATE NOT NULL,
    until_on DATE CHECK (until_on BETWEEN DATE '2024-01-01' AND DATE '2026-12-31'),
    CHECK (since_on <= until_on)
);
--@assert at_most_5_goals_per_match: SELECT NOT EXISTS (SELECT 1 FROM goals WHERE match_id IS NOT NULL GROUP BY match_id HAVING COUNT(*) > 5)
