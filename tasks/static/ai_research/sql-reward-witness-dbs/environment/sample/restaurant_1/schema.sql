-- restaurant_1
CREATE TABLE dining_tables (
    id INTEGER PRIMARY KEY,
    label VARCHAR NOT NULL,
    seats INTEGER CHECK (seats >= 1),
    outdoor BOOLEAN NOT NULL
);
CREATE TABLE staff (
    id INTEGER PRIMARY KEY,
    name VARCHAR NOT NULL,
    role VARCHAR CHECK (role IN ('chef', 'waiter', 'host')),
    wage DECIMAL(10,2) NOT NULL CHECK (wage >= 10 AND wage <= 60)
);
CREATE TABLE dishes (
    id INTEGER PRIMARY KEY,
    name VARCHAR,
    price DECIMAL(10,2) CHECK (price BETWEEN 1 AND 120),
    course VARCHAR NOT NULL CHECK (course IN ('starter', 'main', 'dessert', 'drink')),
    vegan BOOLEAN NOT NULL
);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    table_id INTEGER REFERENCES dining_tables (id),
    waiter_id INTEGER REFERENCES staff (id),
    opened_at TIMESTAMP NOT NULL,
    guests INTEGER NOT NULL CHECK (guests BETWEEN 1 AND 12),
    tip DECIMAL(10,2) NOT NULL CHECK (tip BETWEEN 0 AND 500)
);
CREATE TABLE order_items (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders (id),
    dish_id INTEGER NOT NULL REFERENCES dishes (id),
    qty INTEGER NOT NULL CHECK (qty >= 1 AND qty <= 10),
    comped BOOLEAN
);
CREATE TABLE shifts (
    id INTEGER PRIMARY KEY,
    staff_id INTEGER NOT NULL REFERENCES staff (id),
    work_on DATE,
    hours INTEGER NOT NULL CHECK (hours BETWEEN 1 AND 12)
);
