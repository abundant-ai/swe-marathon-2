-- library_2
CREATE TABLE branches (
    id INTEGER PRIMARY KEY,
    name VARCHAR NOT NULL,
    code VARCHAR NOT NULL,
    seats INTEGER NOT NULL CHECK (seats BETWEEN 0 AND 300)
);
CREATE TABLE authors (
    id INTEGER PRIMARY KEY,
    name VARCHAR,
    born_on DATE
);
CREATE TABLE books (
    id INTEGER PRIMARY KEY,
    author_id INTEGER REFERENCES authors (id),
    title VARCHAR,
    isbn VARCHAR NOT NULL UNIQUE,
    pages INTEGER NOT NULL CHECK (pages BETWEEN 10 AND 2000),
    genre VARCHAR NOT NULL CHECK (genre IN ('novel', 'poetry', 'history', 'science'))
);
CREATE TABLE members (
    id INTEGER PRIMARY KEY,
    branch_id INTEGER NOT NULL REFERENCES branches (id),
    name VARCHAR,
    joined_on DATE NOT NULL,
    premium BOOLEAN
);
CREATE TABLE holds (
    id INTEGER PRIMARY KEY,
    book_id INTEGER REFERENCES books (id),
    member_id INTEGER NOT NULL REFERENCES members (id),
    placed_at TIMESTAMP NOT NULL,
    queue_no INTEGER NOT NULL CHECK (queue_no BETWEEN 1 AND 9)
);
