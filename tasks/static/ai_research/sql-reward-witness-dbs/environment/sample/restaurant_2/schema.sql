-- restaurant_2
CREATE TABLE dining_tables (
    id INTEGER PRIMARY KEY,
    label VARCHAR COLLATE NOCASE NOT NULL UNIQUE,
    seats INTEGER NOT NULL CHECK (seats >= 1),
    outdoor BOOLEAN NOT NULL
);
CREATE TABLE staff (
    id INTEGER PRIMARY KEY,
    name VARCHAR NOT NULL,
    role VARCHAR NOT NULL CHECK (role IN ('chef', 'waiter', 'host')),
    wage DECIMAL(10,2) CHECK (wage >= 10 AND wage <= 60)
);
CREATE TABLE dishes (
    id INTEGER PRIMARY KEY,
    name VARCHAR,
    price DECIMAL(10,2) CHECK (price BETWEEN 1 AND 120),
    course VARCHAR CHECK (course IN ('starter', 'main', 'dessert', 'drink')),
    vegan BOOLEAN
);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY,
    table_id INTEGER NOT NULL REFERENCES dining_tables (id),
    waiter_id INTEGER REFERENCES staff (id),
    opened_at TIMESTAMP NOT NULL,
    guests INTEGER CHECK (guests >= 1),
    tip DECIMAL(10,2) NOT NULL CHECK (tip BETWEEN 0 AND 500)
);
CREATE TABLE order_items (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders (id),
    dish_id INTEGER REFERENCES dishes (id),
    qty INTEGER CHECK (qty >= 1 AND qty <= 10),
    comped BOOLEAN
);
