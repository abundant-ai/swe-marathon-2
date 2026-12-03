-- sports_1
CREATE TABLE venues (
    id INTEGER PRIMARY KEY,
    name VARCHAR,
    capacity INTEGER CHECK (capacity >= 100 AND capacity <= 90000),
    indoor BOOLEAN
);
CREATE TABLE teams (
    id INTEGER PRIMARY KEY,
    name VARCHAR,
    code VARCHAR COLLATE NOCASE NOT NULL UNIQUE,
    founded_on DATE,
    home_id INTEGER NOT NULL REFERENCES venues (id)
);
CREATE TABLE players (
    id INTEGER PRIMARY KEY,
    team_id INTEGER NOT NULL REFERENCES teams (id),
    name VARCHAR NOT NULL,
    shirt INTEGER NOT NULL CHECK (shirt BETWEEN 1 AND 99),
    line_role VARCHAR NOT NULL CHECK (line_role IN ('gk', 'def', 'mid', 'fwd')),
    salary DECIMAL(10,2) NOT NULL CHECK (salary BETWEEN 0 AND 900000)
);
CREATE TABLE matches (
    id INTEGER PRIMARY KEY,
    home_team_id INTEGER NOT NULL REFERENCES teams (id),
    venue_id INTEGER NOT NULL REFERENCES venues (id),
    played_on DATE NOT NULL CHECK (played_on BETWEEN DATE '2024-01-01' AND DATE '2026-12-31'),
    home_goals INTEGER NOT NULL CHECK (home_goals BETWEEN 0 AND 15),
    away_goals INTEGER NOT NULL CHECK (away_goals >= 0)
);
CREATE TABLE injuries (
    id INTEGER PRIMARY KEY,
    player_id INTEGER NOT NULL REFERENCES players (id),
    since_on DATE NOT NULL,
    until_on DATE CHECK (until_on BETWEEN DATE '2024-01-01' AND DATE '2026-12-31'),
    CHECK (since_on <= until_on)
);
