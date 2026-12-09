-- school_3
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
    room_id INTEGER NOT NULL REFERENCES rooms (id),
    title VARCHAR NOT NULL,
    credits INTEGER NOT NULL CHECK (credits >= 1 AND credits <= 6),
    starts_on DATE NOT NULL CHECK (starts_on BETWEEN DATE '2025-01-01' AND DATE '2026-12-31')
);
CREATE TABLE students (
    id INTEGER PRIMARY KEY,
    name VARCHAR,
    born_on DATE,
    school_year INTEGER CHECK (school_year BETWEEN 1 AND 12),
    boarder BOOLEAN NOT NULL
);
CREATE TABLE enrollments (
    id INTEGER PRIMARY KEY,
    student_id INTEGER REFERENCES students (id),
    course_id INTEGER REFERENCES courses (id),
    grade INTEGER NOT NULL CHECK (grade >= 0),
    enrolled_on DATE CHECK (enrolled_on BETWEEN DATE '2025-01-01' AND DATE '2026-12-31')
);
CREATE TABLE absences (
    id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students (id),
    absent_on DATE NOT NULL CHECK (absent_on BETWEEN DATE '2025-01-01' AND DATE '2026-12-31'),
    excused BOOLEAN NOT NULL
);
--@assert at_most_4_enrollments_per_student: SELECT NOT EXISTS (SELECT 1 FROM enrollments WHERE student_id IS NOT NULL GROUP BY student_id HAVING COUNT(*) > 4)
--@assert enrollments_not_before_courses: SELECT NOT EXISTS (SELECT 1 FROM enrollments c JOIN courses p ON c.course_id = p.id WHERE c.enrolled_on < p.starts_on)
