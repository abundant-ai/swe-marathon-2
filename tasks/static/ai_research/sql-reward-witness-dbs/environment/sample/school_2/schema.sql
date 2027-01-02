-- school_2
CREATE TABLE rooms (
    id INTEGER PRIMARY KEY,
    code VARCHAR NOT NULL UNIQUE,
    capacity INTEGER CHECK (capacity >= 5)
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
    credits INTEGER CHECK (credits >= 1),
    starts_on DATE NOT NULL CHECK (starts_on BETWEEN DATE '2025-01-01' AND DATE '2026-12-31')
);
CREATE TABLE students (
    id INTEGER PRIMARY KEY,
    name VARCHAR,
    born_on DATE,
    school_year INTEGER NOT NULL CHECK (school_year >= 1 AND school_year <= 12),
    boarder BOOLEAN
);
CREATE TABLE enrollments (
    id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students (id),
    course_id INTEGER REFERENCES courses (id),
    grade INTEGER NOT NULL CHECK (grade BETWEEN 0 AND 100),
    enrolled_on DATE NOT NULL
);
--@assert at_most_4_enrollments_per_student: SELECT NOT EXISTS (SELECT 1 FROM enrollments WHERE student_id IS NOT NULL GROUP BY student_id HAVING COUNT(*) > 4)
--@assert enrollments_not_before_courses: SELECT NOT EXISTS (SELECT 1 FROM enrollments c JOIN courses p ON c.course_id = p.id WHERE c.enrolled_on < p.starts_on)
