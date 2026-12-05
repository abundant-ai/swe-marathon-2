-- library_3
CREATE TABLE branches (
    id INTEGER PRIMARY KEY,
    name VARCHAR NOT NULL,
    code VARCHAR,
    seats INTEGER NOT NULL CHECK (seats BETWEEN 0 AND 300)
);
CREATE TABLE authors (
    id INTEGER PRIMARY KEY,
    name VARCHAR NOT NULL,
    born_on DATE NOT NULL
);
CREATE TABLE books (
    id INTEGER PRIMARY KEY,
    author_id INTEGER REFERENCES authors (id),
    title VARCHAR NOT NULL,
    isbn VARCHAR NOT NULL UNIQUE,
    pages INTEGER CHECK (pages >= 10 AND pages <= 2000),
    genre VARCHAR CHECK (genre IN ('novel', 'poetry', 'history', 'science'))
);
CREATE TABLE members (
    id INTEGER PRIMARY KEY,
    branch_id INTEGER NOT NULL REFERENCES branches (id),
    name VARCHAR NOT NULL,
    joined_on DATE CHECK (joined_on BETWEEN DATE '2010-01-01' AND DATE '2026-12-31'),
    premium BOOLEAN NOT NULL
);
CREATE TABLE loans (
    id INTEGER PRIMARY KEY,
    book_id INTEGER NOT NULL REFERENCES books (id),
    member_id INTEGER NOT NULL REFERENCES members (id),
    out_on DATE NOT NULL CHECK (out_on BETWEEN DATE '2024-01-01' AND DATE '2026-12-31'),
    back_on DATE NOT NULL CHECK (back_on BETWEEN DATE '2024-01-01' AND DATE '2026-12-31'),
    fine DECIMAL(10,2) NOT NULL CHECK (fine BETWEEN 0 AND 100)
);
--@assert at_most_3_loans_per_member: SELECT NOT EXISTS (SELECT 1 FROM loans WHERE member_id IS NOT NULL GROUP BY member_id HAVING COUNT(*) > 3)
--@assert loans_not_before_members: SELECT NOT EXISTS (SELECT 1 FROM loans c JOIN members p ON c.member_id = p.id WHERE c.out_on < p.joined_on)
