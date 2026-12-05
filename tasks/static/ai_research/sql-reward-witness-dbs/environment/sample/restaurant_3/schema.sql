-- restaurant_3
CREATE TABLE dining_tables (
    id INTEGER PRIMARY KEY,
    label VARCHAR COLLATE NOCASE NOT NULL,
    seats INTEGER CHECK (seats >= 1),
    outdoor BOOLEAN
);
CREATE TABLE staff (
    id INTEGER PRIMARY KEY,
    name VARCHAR NOT NULL,
    role VARCHAR NOT NULL CHECK (role IN ('chef', 'waiter', 'host')),
    wage DECIMAL(10,2) CHECK (wage BETWEEN 10 AND 60)
);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    table_id INTEGER REFERENCES dining_tables (id),
    waiter_id INTEGER REFERENCES staff (id),
    opened_at TIMESTAMP NOT NULL,
    guests INTEGER NOT NULL CHECK (guests BETWEEN 1 AND 12),
    tip DECIMAL(10,2) CHECK (tip >= 0 AND tip <= 500)
);
CREATE TABLE shifts (
    id INTEGER PRIMARY KEY,
    staff_id INTEGER NOT NULL REFERENCES staff (id),
    work_on DATE NOT NULL CHECK (work_on BETWEEN DATE '2025-01-01' AND DATE '2026-12-31'),
    hours INTEGER NOT NULL CHECK (hours >= 1 AND hours <= 12)
);
