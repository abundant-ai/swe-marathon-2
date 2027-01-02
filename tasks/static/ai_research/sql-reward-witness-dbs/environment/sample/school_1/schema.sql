-- school_1
CREATE TABLE rooms (
    id INTEGER PRIMARY KEY,
    code VARCHAR COLLATE NOCASE NOT NULL,
    capacity INTEGER NOT NULL CHECK (capacity >= 5 AND capacity <= 120)
);
CREATE TABLE teachers (
    id INTEGER PRIMARY KEY,
    name VARCHAR NOT NULL,
    hired_on DATE NOT NULL CHECK (hired_on BETWEEN DATE '2000-01-01' AND DATE '2026-12-31'),
    subject VARCHAR NOT NULL CHECK (subject IN ('math', 'art', 'music', 'biology', 'history'))
);
CREATE TABLE courses (
    id INTEGER PRIMARY KEY,
    teacher_id INTEGER NOT NULL REFERENCES teachers (id),
    room_id INTEGER REFERENCES rooms (id),
    title VARCHAR,
    credits INTEGER CHECK (credits BETWEEN 1 AND 6),
    starts_on DATE NOT NULL
);
CREATE TABLE students (
    id INTEGER PRIMARY KEY,
    name VARCHAR,
    born_on DATE CHECK (born_on BETWEEN DATE '2005-01-01' AND DATE '2020-12-31'),
    school_year INTEGER NOT NULL CHECK (school_year >= 1),
    boarder BOOLEAN
);
CREATE TABLE enrollments (
    id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students (id),
    course_id INTEGER NOT NULL REFERENCES courses (id),
    grade INTEGER CHECK (grade >= 0),
    enrolled_on DATE NOT NULL
);
CREATE TABLE absences (
    id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students (id),
    absent_on DATE NOT NULL CHECK (absent_on BETWEEN DATE '2025-01-01' AND DATE '2026-12-31'),
    excused BOOLEAN
);
