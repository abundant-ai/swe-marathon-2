-- sports_3
CREATE TABLE venues (
    id INTEGER PRIMARY KEY,
    name VARCHAR,
    capacity INTEGER CHECK (capacity BETWEEN 100 AND 90000),
    indoor BOOLEAN NOT NULL
);
CREATE TABLE teams (
    id INTEGER PRIMARY KEY,
    name VARCHAR NOT NULL,
    code VARCHAR COLLATE NOCASE NOT NULL UNIQUE,
    founded_on DATE NOT NULL,
    home_id INTEGER REFERENCES venues (id)
);
CREATE TABLE players (
    id INTEGER PRIMARY KEY,
    team_id INTEGER REFERENCES teams (id),
    name VARCHAR,
    shirt INTEGER NOT NULL CHECK (shirt >= 1 AND shirt <= 99),
    line_role VARCHAR NOT NULL CHECK (line_role IN ('gk', 'def', 'mid', 'fwd')),
    salary DECIMAL(10,2) NOT NULL CHECK (salary BETWEEN 0 AND 900000)
);
CREATE TABLE matches (
    id INTEGER PRIMARY KEY,
    home_team_id INTEGER REFERENCES teams (id),
    venue_id INTEGER NOT NULL REFERENCES venues (id),
    played_on DATE NOT NULL CHECK (played_on BETWEEN DATE '2024-01-01' AND DATE '2026-12-31'),
    home_goals INTEGER NOT NULL CHECK (home_goals >= 0),
    away_goals INTEGER CHECK (away_goals BETWEEN 0 AND 15)
);
CREATE TABLE injuries (
    id INTEGER PRIMARY KEY,
    player_id INTEGER REFERENCES players (id),
    since_on DATE NOT NULL,
    until_on DATE NOT NULL CHECK (until_on BETWEEN DATE '2024-01-01' AND DATE '2026-12-31'),
    CHECK (since_on <= until_on)
);
