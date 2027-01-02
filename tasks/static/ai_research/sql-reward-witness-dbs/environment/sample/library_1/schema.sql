-- library_1
CREATE TABLE branches (
    id INTEGER PRIMARY KEY,
    name VARCHAR,
    code VARCHAR COLLATE NOCASE NOT NULL,
    seats INTEGER NOT NULL CHECK (seats >= 0 AND seats <= 300)
);
CREATE TABLE authors (
    id INTEGER PRIMARY KEY,
    name VARCHAR NOT NULL,
    born_on DATE CHECK (born_on BETWEEN DATE '1900-01-01' AND DATE '2005-12-31')
);
CREATE TABLE books (
    id INTEGER PRIMARY KEY,
    author_id INTEGER REFERENCES authors (id),
    title VARCHAR,
    isbn VARCHAR COLLATE NOCASE NOT NULL,
    pages INTEGER NOT NULL CHECK (pages BETWEEN 10 AND 2000),
    genre VARCHAR NOT NULL CHECK (genre IN ('novel', 'poetry', 'history', 'science'))
);
CREATE TABLE members (
    id INTEGER PRIMARY KEY,
    branch_id INTEGER NOT NULL REFERENCES branches (id),
    name VARCHAR,
    joined_on DATE,
    premium BOOLEAN NOT NULL
);
CREATE TABLE holds (
    id INTEGER PRIMARY KEY,
    book_id INTEGER REFERENCES books (id),
    member_id INTEGER REFERENCES members (id),
    placed_at TIMESTAMP NOT NULL,
    queue_no INTEGER NOT NULL CHECK (queue_no BETWEEN 1 AND 9)
);
